"""The release keeper (`orch github release`, ORCH-225): takes a release from green develop to installed on
this computer, for a repeating automation (no AI call; a pass with nothing to do costs no tokens and writes
nothing).

One pass moves the release one phase on (state: .orch/run/release-keeper.json):
  idle     develop has unreleased pull requests and the last release is MIN_GAP_H (3) hours ago or more, or
           one of them carries the GitHub label urgent: the candidate is the newest fully green develop
           commit (ORCH-314). Covered already when the nightly runs of the release workflows on that very
           commit are green; else the keeper dispatches them itself on a branch release-test/<N>-<sha> at
           that commit, so they run on it and not on a newer develop head (ORCH-1475) -> testing. Runs are
           judged job by job: the roll-up job (ROLLUP_JOBS) and known-red jobs (--known-red <job>=<ticket>,
           while that ticket is open) neither block nor wait; they are named in the highlights.
  testing  every run on the candidate green -> cut: branch release/part<N>-<MMDD> from the candidate in
           its own worktree, merge main with -s ours (tree equals develop), push, open the pull request
           into main -> its checks. A red run -> one top ticket (a helper starts at once) and the candidate is
           skipped until develop moves.
  gate     the release pull request's checks: green -> the Merge card on the role ticket (orch ask
           --merge --release) -> card. Red -> its failed jobs run once more (a flaky test, ORCH-1023); red
           again -> one top ticket; when develop moves past it the old pull
           request is closed and the release is cut again from scratch.
  card     `orch review tend-releases` merges it when the owner allowed it (workflow.release_merge), also
           when its only red checks have a named exception (ORCH-178);
           otherwise the owner clicks Merge. Merged -> installed.
  merged   `orch update` here; when a server folder (github.release_servers) changed the deploy is prepared
           (the CI-built program fetched and checked, production's program read over ssh, read only, new
           settings and data changes listed) and a deploy card asked (production: the owner's go; on "Deploy
           now" a helper ticket gets the prepared program; with github.release_deploy_by no server key is
           used, the card offers to ask that workspace and on yes it gets one text, releasehandover.py), the
           highlights as a short note on the role ticket,
           companion/ changed since the newest companion-vX.Y.Z tag -> one "Companion X.Y.Z release" ticket
           with the change list (ORCH-3397; signing stays the owner's release.sh run), the release worktree
           removed -> idle.
Release proof (ORCH-456): a red check holds the release unless a person recorded a named exception for it
(`orch github release-exception "<check>" --ticket <key> --until <date>`, shown on the Merge card and in the
note; the keeper records one itself, for FIX_DAYS, when its "Release N checks are red" ticket links a fix pull
request, ORCH-178); and the walks named in github.release_walks (install walk, services test, click-through
pass) each get a helper ticket when the release is cut; the Merge card waits until every walk recorded a pass
(`orch github release-walk <N> <walk> pass|fail "<line>"`). At most one walk set a day (ORCH-3322): a later
cut that day gets no walks of its own and its Merge card names the walked release it relies on. A release
that reached main without that proof is written on the role ticket.
A red after-merge run on develop (ORCH-1128; the workflows of github.release_after_merge, default the first
release workflow): its failed jobs run once more (GitHub's attempt counter, so never twice); still red opens
the red-develop fix ticket, whose pull request goes first in the merge queue; when no
pull request of that ticket is in the queue REVERT_AFTER_H (2) hours after it opened, the pull request that
broke develop is undone by a revert pull request through the queue (never a push), only when one suspect is
clear (the only merge since the last green commit, or the only one that touched what the failed tests name).
A red test run of the candidate: its failed jobs run once more; red again drops the candidate and opens the
ticket (ORCH-6233). The Merge card names what was green only on the second try.
A release is cut only from a develop commit where every after-merge workflow finished green.
Every pass also runs the security check (secreview.py, ORCH-317): pull requests touching the servers, sign-in,
secrets or what leaves this computer get a security review helper by themselves, and the idle phase cuts
nothing until each of them in the release has an OK.
A run or release check that is red only because jobs hit their time limit with no failed test in their log is
run once more (per run and release) before the release is blocked or closed (ORCH-1050).
A run that was only called off is not red (cicancel.py, ORCH-6436).
A run with a job still in progress past its timeout-minutes + 15 minutes (a lost runner) is cancelled and
its failed jobs run once more, once per run, with a line on the role ticket (cihang.py, ORCH-3395).
A release pull request the keeper did not cut is only watched. `orch github release-hold "<why>"` stops
cutting (a running release goes on); `orch github release-hold off` lifts it.

Off until the owner names the role ticket, the repository and the local clone (`orch config set
github.release_keeper <ticket>`, `github.release_repo <owner/name>`, `github.release_clone <folder>`). Nothing
happens while automation is paused. The keeper's own GitHub and git writes (push, release pull request,
dispatch, close) run with the login of github.release_env (a shell file sourced first) and are checked to be
github.release_bot before the first write; the merge into main is never the keeper's: it is the owner's
click or `orch review tend-releases` with the owner's own gh login.

A read from GitHub that got no answer (a network error, never a refusal) is tried again in the same pass,
up to 3 times; one that still fails counts as not read, as before, and the pass says so in one line
(ORCH-6088). Starting a release's runs over a lost connection: releasestart.py (ORCH-6485).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace

from orch import (
    brake,
    cicancel,
    cihang,
    config,
    ghmerge,
    mergequeue,
    modelpick,
    redrun,
    releasehandover,
    releasestart,
    releaseworktree,
    runs,
    secdelta,
    secreview,
    tickets,
)
from orch.errors import Refused
from orch.nightlyred import flaws_red, quarantine_red
from orch.releasestart import NO_ANSWER, REFUSAL, NoAnswer

BY = "agent:release-keeper"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9-]{1,39}$")
HOST_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}@[A-Za-z0-9_.:-]{1,253}$")
SERVER_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
WALK_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}(=[A-Za-z0-9:_-]{1,60})?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WORKFLOW_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}\.ya?ml(:[A-Za-z0-9_-]{1,40}=[A-Za-z0-9_.-]{0,80})*$")
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")

MIN_GAP_H = 3  # at most one release this often while pull requests wait (manager, 17 Nov) ...
URGENT_LABEL = "urgent"  # ... at once for a merged pull request with this GitHub label
# A pull request labelled "fix for release 33" is checked alone in the merge queue and, once merged into
# develop, shipped at once as release 33.1 (main + only that change), without pace or other work (ORCH-552).
FIX_LABEL_RE = re.compile(r"^fix[ -]for[ -]release[ -]([1-9][0-9]{0,5})$", re.IGNORECASE)


def fix_target(labels) -> int | None:
    """The release a pull request fixes, from its GitHub labels ("fix for release 33" -> 33), else None."""
    for lb in labels or []:
        name = lb.get("name") if isinstance(lb, dict) else lb
        hit = FIX_LABEL_RE.match(name) if isinstance(name, str) else None
        if hit:
            return int(hit[1])
    return None


PHASE_CHECKS = "gate"  # the stored phase of a release whose pull request waits for checks and its card
REPLACEABLE_JOB = "mobile"  # the one job another develop push may replace (ORCH-6346)
ROLLUP_JOBS = {"gate"}  # a roll-up of the other jobs: the jobs themselves are judged
# The checks a release pull request must REPORT before it is judged: the required checks of the branch it goes
# INTO (main). main has none of its own today, so the roll-up. Never develop's: develop's banned-words is
# skipped on release/* into main by design.
REQUIRED_FALLBACK = ["gate"]
# Flaky checks out of the merge queue run in this workflow (ORCH-2363): nightly on develop and on every push
# to a release branch, never required. Its checks never count for a release pull request; a red nightly run
# opens one "later" ticket (quarantine_red).
QUARANTINE_WORKFLOW = "quarantine"
QUARANTINE_FILE = ghmerge.QUARANTINE_FILE  # the Merge click tells its checks by this file as well
# The held package versions against the OSV database (ORCH-6325, known-flaws.yml, started by the ci nightly):
# never required either; a red nightly run opens one ticket with a helper (flaws_red).
FLAWS_WORKFLOW = ghmerge.FLAWS_NAME
FLAWS_WORDS = "A held package version has a known flaw with a fix"
# in the name of the manual run an orch repeat starts at a nightly's time (devexpert.NIGHTLY, ORCH-3132)
NIGHTLY_TITLE = "(nightly)"

QUARANTINE_WORDS = "Quarantined CI checks are red (later)"
# A job GitHub stopped at its timeout-minutes (the check run's annotation) whose log has no failed test runs
# once more per release before the release is blocked or closed (ORCH-1050).
TIME_LIMIT_RE = re.compile(r"exceeded the maximum execution time", re.I)
FAILED_TEST_RE = re.compile(r"\bFAILED\s+\S+::|\b\d+ (?:failed|errors?)\b")
PASSED_RE = re.compile(r"\b\d+ passed\b[^\n]* in [\d.]+s\b")  # pytest's closing line
REVERT_AFTER_H = 2  # a red develop with no fix in the merge queue this long: revert the suspect (ORCH-1128)
TAKE_IN = re.compile(r"^Merge queue: take in #(\d+)$")  # a member of a merge queue group
TEST_TIMEOUT_H = 4  # dispatched runs that have not finished after this: say it once, dispatch again next pass
# The full-signal runs are dispatched on a branch of their own that points at the picked commit (ORCH-1475,
# #1508): `gh workflow run --ref develop` runs on develop's HEAD, which is often newer than the green commit a
# release is cut from, so the keeper waited for runs that were never started. Removed when testing ends.
TEST_BRANCH = redrun.TEST_BRANCH
# Builds the server programs of the commit on the test branch, with no cache and no tests (ORCH-5297): the
# only hand-started workflow whose program a release may deploy.
PROGRAMS = "release-programs.yml"
OWN_RUNS_KEPT = 60  # ids of the keeper's own test runs kept in the state: far past the days GitHub lists
KEEP_STAGED = 2  # newest prepared programs kept per server (rollback)
PASSED = ("SUCCESS", "SKIPPED", "NEUTRAL")
NOT_YET = ("PENDING", "EXPECTED")  # a commit status that has not reported: waited for, never a failed check
DONE = {"done", "dropped", "wontdo", "archived"}
STATE_MAX = 4 * 1024 * 1024  # a larger state is not read
STATE_ROOM = 512 * 1024  # written at most (ORCH-6068: always less than what is read)
NOTE_MAX = 1900
TICKET_FIELDS = ("id", "key", "title", "status", "refs", "note", "summary")  # of every ticket, per pass
TITLE_MAX = 90
MERGE_LINE = re.compile(r"^Merge pull request #(\d+) from \S")  # GitHub's own merge commit subject
RELEASE_MERGE = re.compile(r"Release \d+: merge main")
DEPLOY_ASK = "changed the"  # words of the deploy card, found again in the answer
# ORCH-4076: a card's question is one short sentence (cardkinds.QUESTION_WORDS_MAX words); what decides it
# goes on the card as --fact lines, each at most tickets.BECAUSE_MAX characters, at most tickets.FACTS_MAX.
# The deploy question once carried each server's prepared line and grew past the word limit: orch ask refused
# every deploy card from release 80 on, the keeper stopped after three tries and nobody saw it for days.
FACT_MAX = tickets.BECAUSE_MAX
FACTS_MAX = tickets.FACTS_MAX
# A deploy card that was not saved is tried again on a later pass: after these minutes for the 2nd, 3rd and
# 4th try, then every last one, until it is saved or the deploy is no longer waiting. Never given up.
ASK_WAITS_MIN = (15, 60, 240)
ASK_ERROR_MAX = 200  # the refusal of orch ask, as kept in the state and shown in orch needs
# orch Companion (companion/) is released apart from orch: made by the owner's release.sh and tagged
# companion-vX.Y.Z. A release that brings companion/ changes since that tag opens one ticket (ORCH-3397).
COMPANION_DIR = "companion/"
COMPANION_TAG = re.compile(r"^companion-v(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
COMPANION_TITLE = re.compile(r"^Companion \d+\.\d+\.\d+ release$")

# ---------------------------------------------------------------- settings

SETTINGS = {
    "github.release_keeper": "the role ticket (questions, notes, parent of red tickets)",
    "github.release_repo": "owner/name of the repository",
    "github.release_clone": "the local git clone the release worktrees come from",
    "github.release_worktrees": "the folder for release worktrees (default: beside the clone)",
    "github.release_workflows": "the full-signal workflows, e.g. ci.yml:windows=true,e2e.yml",
    "github.release_env": "a shell file that sets the bot's GitHub login for the keeper's writes",
    "github.release_bot": "the GitHub login the keeper's writes must use",
    "github.release_servers": "folders whose change needs a production deploy, e.g. relay,publish",
    "github.release_deploy_host": "user@host of production, read only over ssh (program checksum)",
    "github.release_deploy_key": "the ssh key for that read",
    "github.release_deploy_by": "the workspace that installs the servers: the keeper holds no server key, "
    "asks you and hands the install to it over the relay",
    "github.release_server_health": "the public health page of each server, which names the commit it runs: "
    "relay=https://.../health,publish=https://.../health",
    "github.release_deploy_script": "the install command the deploy helper runs after the owner's go",
    "github.release_security_paths": "files whose change needs a security review before a release "
    "(default: servers, sign-in, secrets, what leaves this computer, CI)",
    "github.security_reviews_per_day": "security review helpers the keeper starts for one release "
    f"(default {secreview.PER_DAY}; counts again after each release)",
    "github.security_review_call": "commands that give each security review a first look as one call, tried "
    "in order, comma separated, each a full path and its words; {prompt} is the prompt file (without it the "
    "prompt comes on stdin). "
    "A helper runs only when the call finds High or Medium or fails (default: none, a helper every time)",
    "github.release_walks": "walks every release needs before its Merge card, each a name or name=skill, "
    "e.g. install=release-walk,services,clickthrough",
    "github.release_walk_call": "one command that runs a walk as a script first, a full path and its words; "
    "{commit} is the release commit, {walk} the walk's name, {out} the folder it writes findings.json and "
    "steps.md to. A walk with no findings is recorded as passed with no helper; a helper starts only when it "
    "found something or could not run (default: none, a helper for every walk)",
    "github.release_after_merge": "the workflows every develop commit must pass after the merge, e.g. "
    "ci.yml,after-merge.yml (default: the first release workflow)",
    "github.release_revert_hours": f"hours a red develop waits for a fix in the merge queue before the "
    f"keeper opens a revert pull request (default {REVERT_AFTER_H}; never: no revert)",
}
SETTING_KEYS = tuple(SETTINGS)


def _raw(root: Path | None, name: str) -> str | None:
    if root is None:
        return None
    try:
        v = (config.read(root).get("github") or {}).get(name)
    except (Refused, OSError):
        return None
    return v.strip() if isinstance(v, str) and v.strip() else None


def get(root: Path | None, key: str) -> str | None:
    """The value of one github.release_* setting, or None."""
    return _raw(root, key.split(".", 1)[1])


def _path_ok(v: str) -> str:
    p = Path(v).expanduser()
    if not p.is_absolute():
        raise Refused("Give the full path of the folder or file.")
    return str(p)


def set_setting(root: Path, key: str, value: str) -> str | None:
    """`orch config set github.release_* <value>`; off clears it. Refused with a plain reason when wrong."""
    if key not in SETTINGS:
        raise Refused(f"Unknown setting {key}.")
    name = key.split(".", 1)[1]
    v = (value or "").strip()
    if v.lower() in ("off", "none", ""):
        config.set_key(root, "github", name, None)
        return None
    if name == "release_keeper":
        t = tickets.load(root, tickets.resolve(root, v))  # an unknown ticket is refused here
        v = str(t.get("key") or t["id"])
    elif name == "release_repo" and not REPO_RE.match(v):
        raise Refused("Name the repository as owner/name, for example acme/app.")
    elif name in ("release_clone", "release_worktrees", "release_env", "release_deploy_key"):
        v = _path_ok(v)
        if name == "release_clone" and not (Path(v) / ".git").exists():
            raise Refused(f"{v} is not a git clone.")
    elif name == "release_bot" and not LOGIN_RE.match(v):
        raise Refused("Give the GitHub login, for example acme-bot.")
    elif name == "release_deploy_host" and not HOST_RE.match(v):
        raise Refused("Give production as user@host.")
    elif name == "release_servers":
        parts = [x.strip() for x in v.split(",") if x.strip()]
        if not parts or any(not SERVER_RE.match(x) for x in parts):
            raise Refused("Give the server folders separated by commas, for example relay,publish.")
        v = ",".join(parts)
    elif name == "release_workflows":
        parts = [x.strip() for x in v.split(",") if x.strip()]
        if not parts or any(not WORKFLOW_RE.match(x) for x in parts):
            raise Refused(
                "Give workflow files separated by commas, inputs after a colon: ci.yml:windows=true,e2e.yml"
            )
        v = ",".join(parts)
    elif name == "release_deploy_script":
        v = _path_ok(v)
    elif name == "release_deploy_by":
        if not releasehandover.BY_RE.match(v):
            raise Refused("Give the other workspace's name as one word, for example Operations.")
    elif name == "release_server_health":
        parts = [x.strip() for x in v.split(",") if x.strip()]
        urls = releasehandover.health_urls(v)
        if not parts or len(urls) != len(parts) or any(not SERVER_RE.match(x) for x in urls):
            raise Refused(
                "Give each server's health page as name=https address, separated by commas: "
                "relay=https://relay.example.com/health"
            )
        v = ",".join(parts)
    elif name == "release_security_paths":
        v = secreview.check_patterns(v)
    elif name == "security_reviews_per_day":
        v = secreview.check_limit(v)
    elif name == "security_review_call":
        from orch import seccall, worktrees

        if worktrees._agent_ticket(root) is not None:  # a helper must not pick who reviews (ORCH-1591)
            raise Refused("Only a person sets who gives security reviews their first look.")
        v = seccall.check_commands(v)
    elif name == "release_walk_call":
        from orch import walkcall, worktrees

        if worktrees._agent_ticket(root) is not None:  # a helper must not decide how its own walks run
            raise Refused("Only a person sets the walk script.")
        v = walkcall.check_command(v)
    elif name == "release_after_merge":
        parts = [x.strip() for x in v.split(",") if x.strip()]
        if not parts or any(not WORKFLOW_RE.match(x) or ":" in x for x in parts):
            raise Refused("Give workflow files separated by commas: ci.yml,after-merge.yml")
        v = ",".join(parts)
    elif name == "release_revert_hours":
        v = v.lower()
        if v != "never":
            try:
                ok = 0 < float(v) <= 72
            except ValueError:
                ok = False
            if not ok:
                raise Refused("Give the hours as a number from 0.5 to 72, or never.")
    elif name == "release_walks":
        parts = [x.strip() for x in v.split(",") if x.strip()]
        if not parts or any(not WALK_RE.match(x) for x in parts):
            raise Refused(
                "Give the walks separated by commas, each a short name or name=skill: "
                "install=release-walk,services,clickthrough"
            )
        v = ",".join(parts)
    config.set_key(root, "github", name, v)
    return v


def workflows(spec: str | None) -> list[tuple[str, list[str]]]:
    """[(file, dispatch inputs as gh flags)] from "ci.yml:windows=true,e2e.yml"."""
    out = []
    for item in [x.strip() for x in (spec or "ci.yml").split(",") if x.strip()]:
        name, *inputs = item.split(":")
        flags: list[str] = []
        for kv in inputs:
            flags += ["-f", kv]
        out.append((name, flags))
    return out


def walks(spec: str | None) -> list[tuple[str, str | None]]:
    """[(walk name, skill or None)] from "install=release-walk,services"."""
    out = []
    for item in [x.strip() for x in (spec or "").split(",") if x.strip()]:
        name, _, skill = item.partition("=")
        out.append((name, skill or None))
    return out


class Cfg:
    """The keeper's settings for one pass."""

    def __init__(self, root: Path | None = None, **over):
        g = lambda n: over.get(n, _raw(root, f"release_{n}"))  # noqa: E731
        self.role = g("keeper")
        self.repo = g("repo") or "owner/repo"
        clone = g("clone")
        self.clone = Path(clone) if clone else None
        wts = g("worktrees")
        self.worktrees = (
            Path(wts) if wts else (self.clone.parent / f"{self.clone.name}-releases" if self.clone else None)
        )
        self.workflows = workflows(g("workflows"))
        self.env = Path(g("env")) if g("env") else None
        self.bot = g("bot")
        self.servers = tuple(x for x in (g("servers") or "").split(",") if x)
        self.deploy_host = g("deploy_host")
        self.deploy_key = Path(g("deploy_key")) if g("deploy_key") else None
        self.deploy_script = g("deploy_script")
        self.deploy_by = g("deploy_by")
        self.health = releasehandover.health_urls(g("server_health"))
        self.security_paths = g("security_paths")
        self.security_limit = over.get("security_limit", _raw(root, "security_reviews_per_day"))
        self.security_call = over.get("security_call", _raw(root, "security_review_call"))
        self.walks = walks(g("walks"))
        self.walk_call = g("walk_call")
        am = [x.strip() for x in str(g("after_merge") or "").split(",") if x.strip()]
        self.after_merge = am or [self.workflows[0][0] if self.workflows else "ci.yml"]
        rh = str(g("revert_hours") or REVERT_AFTER_H).strip().lower()
        try:
            self.revert_hours: float | None = None if rh == "never" else float(rh)
        except ValueError:
            self.revert_hours = float(REVERT_AFTER_H)
        self.run_dir = runs.run_dir(root) if root is not None else Path(over.get("run_dir") or ".")

    @property
    def state_path(self) -> Path:
        return self.run_dir / "release-keeper.json"

    @property
    def deployed_path(self) -> Path:
        return self.run_dir / "release-deployed.json"

    @property
    def hold_path(self) -> Path:
        return self.run_dir / "release-hold.txt"

    @property
    def exceptions_path(self) -> Path:
        return self.run_dir / "release-exceptions.json"

    @property
    def walks_path(self) -> Path:
        return self.run_dir / "release-walks.json"

    @property
    def stage_dir(self) -> Path:
        return self.run_dir / "release-staged"


# ---------------------------------------------------------------- time and checks (pure)


# ORCH-6088: what gh prints when GitHub gave no answer. A number GitHub answered with (401, 403, 404, 422 ...)
# is a refusal, whatever else the line says. Narrower than ghmerge.NET_ERROR: of the 5xx only 502 to 504.
RETRY_PAUSES = (2, 5, 10)  # seconds before each next try of one read
# seconds all next tries of one pass may take together, pauses included: a script may run an hour and the next
# pass comes after 30 minutes, so a GitHub that is away for long never makes a pass run into its time limit
RETRY_PASS_S = 180
RETRY_MIN_S = 5  # no new try with less than this left


def is_read(args: list[str]) -> bool:
    """These gh words only read. Everything not known as a read counts as a write: it is made once."""
    if args[:1] == ["api"]:
        if args[1:2] == ["graphql"]:
            fields = [a for a in args[2:] if a not in ("-f", "-F")]
            asks = [a for a in fields if a.startswith("query=")]
            return (
                len(asks) == 1
                and asks[0].startswith("query=query")
                and not any(a.startswith("-") for a in fields)
            )
        return all(a == "--jq" for a in args[1:] if a.startswith("-"))
    return args[:2] in (["pr", "list"], ["pr", "view"], ["run", "list"], ["run", "view"])


def now() -> datetime:
    return datetime.now(UTC)


def ts(s) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


SHARD = re.compile(r", [0-9]{1,3}/[0-9]{1,3}\)")
PART_ONLY = re.compile(r" \([0-9]{1,3}/[0-9]{1,3}\)")


def job_done(j: dict) -> bool:
    """A job has finished when GitHub says completed, or when it already carries a conclusion: GitHub can
    leave a finished job's status at in_progress (7 Dec, release 70: ci run 47805917327 completed success,
    its 'route' job in_progress with conclusion success and every step completed), and the keeper waited
    4 h on it (ORCH-3381). GitHub sets a conclusion only when the job ends."""
    return j.get("status") == "completed" or bool(j.get("conclusion"))


def known_name(name: str, names) -> str | None:
    """The entry of `names` that covers job `name`: the same name, or the job without its part. A job split
    into parts (ORCH-315, "workspace / test (windows-latest, 3/6)") is covered by "workspace / test
    (windows-latest)", so a known-red entry keeps working when CI splits the job."""
    if name in names:
        return name
    for n in names:  # only a part number ("3/6") is added; another matrix axis is another job
        if n.endswith(")") and name.startswith(n[:-1] + ", ") and SHARD.fullmatch(name[len(n) - 1 :]):
            return n
        # a job whose only matrix axis is its part: "e2e" covers "e2e (1/2)" (the full e2e runs in parts,
        # ORCH-2399)
        if name.startswith(n + " (") and PART_ONLY.fullmatch(name[len(n) :]):
            return n
    return None


def _ignored(c: dict, ignore) -> bool:
    """A check that does not count: named in `ignore` (known red, roll-ups), of a never required workflow
    (quarantine, known-flaws), or the Windows check that is yellow for good (ORCH-6645)."""
    return (
        c.get("workflowName") in (QUARANTINE_WORKFLOW, FLAWS_WORKFLOW)
        or ghmerge.short_windows(c)
        or known_name(c.get("name") or c.get("context") or "", ignore) is not None
    )


def checks_green(rollup, ignore=frozenset()) -> str:
    """green, red or pending for a pull request's statusCheckRollup (newest run of each check counts); checks
    named in `ignore` (known red, roll-ups) and those of the quarantine workflow do not count."""
    rollup = [c for c in rollup or [] if not _ignored(c, ignore)]
    if not rollup:
        return "pending"
    last: dict = {}
    for n, c in enumerate(rollup):
        key = (c.get("workflowName"), c.get("name") or c.get("context") or n)
        when = str(c.get("startedAt") or "")
        if key not in last or when >= last[key][0]:
            last[key] = (when, c)
    state, good = "green", 0
    for _, c in last.values():
        if "state" in c and "status" not in c:
            word = c.get("state")
            if word in NOT_YET:
                state = "pending" if state == "green" else state
                continue
        elif c.get("status") != "COMPLETED":
            state = "pending" if state == "green" else state
            continue
        else:
            word = c.get("conclusion")
        if word not in PASSED:
            return "red"
        good += word == "SUCCESS"
    return state if good or state != "green" else "pending"


RUN_URL = re.compile(r"/actions/runs/(\d+)")


def _newest_failed(rollup, ignore=frozenset()) -> list[dict]:
    """The failed checks, the newest try of each (not ignored)."""
    last: dict = {}
    for n, c in enumerate(rollup or []):
        name = c.get("name") or c.get("context") or ""
        if _ignored(c, ignore):
            continue
        key, when = (c.get("workflowName"), name or n), str(c.get("startedAt") or "")
        if key not in last or when >= last[key][0]:
            last[key] = (when, c)
    out = []
    for _, c in last.values():
        word = c.get("conclusion") if "status" in c else c.get("state")
        if c.get("status") in (None, "COMPLETED") and word not in PASSED and word not in (None, *NOT_YET):
            out.append(c)
    return out


def failed_runs(rollup, ignore=frozenset()) -> list[str]:
    """The Actions run ids of the failed checks (newest try of each check counts), for one more try."""
    out = []
    for c in _newest_failed(rollup, ignore):
        m = RUN_URL.search(str(c.get("detailsUrl") or c.get("targetUrl") or ""))
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def failed_before(rollup, since: datetime, ignore=frozenset()) -> bool:
    """A failed check whose newest try started before `since`: the run again has not reported it yet."""
    for c in _newest_failed(rollup, ignore):
        started = ts(c.get("startedAt"))
        if started is None or started < since:
            return True
    return False


def not_reported(rollup, names) -> list[str]:
    """The checks in `names` the pull request has not reported as finished yet (newest run of each counts)."""
    last: dict = {}
    for c in rollup or []:
        name = c.get("name") or c.get("context")
        when = str(c.get("startedAt") or "")
        if name in names and (name not in last or when >= last[name][0]):
            last[name] = (when, c)
    out = []
    for name in names:
        c = last.get(name, ("", None))[1]
        done = c is not None and (
            c.get("state") not in (None, *NOT_YET)
            if "state" in c and "status" not in c
            else c.get("status") == "COMPLETED"
        )
        if not done:
            out.append(name)
    return out


def failed_checks(rollup, ignore=frozenset()) -> list[str]:
    out = []
    for c in _newest_failed(rollup, ignore):  # an older failed try of a check that passed since is no red
        if _ignored(c, ignore):
            continue
        word = c.get("conclusion") if "status" in c else c.get("state")
        if (c.get("status") in (None, "COMPLETED")) and word not in PASSED and word not in (None, *NOT_YET):
            out.append(str(c.get("name") or c.get("context") or "?"))
    return sorted(set(out))


# a failure line of a failed job's log (pytest -rfE, node --test, the click-throughs);
# `gh run view --log-failed` puts "<job>\t<step>\t<time> " in front of each line
_FAILED_LINE = re.compile(r"^(?:[^\t\n]*\t[^\t\n]*\t\S+ )?\s*(?:FAILED|ERROR|not ok|✖)\s.*$", re.MULTILINE)
_TEST_FILE = re.compile(r"[\w./-]*?([\w-]+\.(?:py|cjs|mjs|js|ts|swift|rs))\b")
_WORD = re.compile(r"[a-z0-9]+")
_NOISE = frozenset(
    {"test", "tests", "spec", "src", "py", "js", "cjs", "mjs", "ts", "rs", "swift", "the", "and"}
)


def failed_test_files(log: str, most: int = 20) -> list[str]:
    """The test file names a failed job's log names on its failure lines, in order, each once."""
    out: list[str] = []
    for line in _FAILED_LINE.findall(log or ""):
        for name in _TEST_FILE.findall(line):
            if name not in out:
                out.append(name)
    return out[:most]


def queue_merge(subject: str, repo: str) -> bool:
    """The merge commit of a merge queue group: GitHub's merge line for a branch orch-queue/... of the
    repository itself (a fork's branch of the same name is not the queue's)."""
    owner = repo.split("/", 1)[0]
    return (
        re.fullmatch(rf"Merge pull request #\d+ from {re.escape(owner)}/orch-queue/\S+", subject) is not None
    )


def _words(text: str) -> frozenset[str]:
    return frozenset(w for w in _WORD.findall(text.lower()) if len(w) >= 3 and w not in _NOISE)


def suspect(members: list[dict], tests: list[str]) -> dict | None:
    """The one pull request that broke develop, or None when that is not clear (no guessing: a wrong revert
    costs more than the wait). The only one merged since the last green commit; else the only one that changed
    a failed test file; else the only one whose changed paths share the most words with the failed tests'
    names (test_sessions.py -> sessions)."""
    if len(members) == 1:
        return members[0]
    if not members or not tests:
        return None
    names = set(tests)
    touched = [m for m in members if names & {Path(f).name for f in m.get("files") or []}]
    if len(touched) == 1:
        return touched[0]
    want = frozenset().union(*(_words(t) for t in tests))
    got = [(len(want & frozenset().union(*(_words(f) for f in m.get("files") or []))), m) for m in members]
    top = max(n for n, _ in got)
    best = [m for n, m in got if n == top]
    return best[0] if top and len(best) == 1 else None


def parse_known(items: list[str] | None) -> dict[str, str]:
    """--known-red "<job>=<ticket>": a job that is red for a known reason while that ticket is open."""
    out = {}
    for item in items or []:
        job, sep, tid = str(item).rpartition("=")
        if not sep or not job.strip() or not tid.strip() or len(job) > 120:
            raise Refused(
                '--known-red needs "<job name>=<ticket>", for example "workspace / test (windows)=ORCH-32".'
            )
        out[job.strip()] = tid.strip()
    return out


# ---------------------------------------------------------------- the world (every read and write outside)


def is_orch_nightly(r: dict) -> bool:
    """A manual run that an orch repeat started as a workflow's nightly (its name ends in "(nightly)")."""
    return r.get("event") == "workflow_dispatch" and NIGHTLY_TITLE in str(r.get("displayTitle") or "")


def as_nightly(r: dict) -> dict:
    """The run, read as a schedule run when orch started it as the nightly; any other run as it is."""
    return {**r, "event": "schedule"} if is_orch_nightly(r) else r


class World:
    """Every read and write outside the keeper. `sim` (a recorded dict) replaces it in tests."""

    def __init__(self, root: Path | None, cfg: Cfg, sim: dict | None = None, dry: bool = False, known=None):
        self.root, self.cfg, self.sim, self.dry, self.did = root, cfg, sim, dry, []
        self.dispatched: list[tuple[str, str]] = []  # (workflow, ref) of every dispatch this pass
        self.left_branches: list[str] = []  # test branches whose deletion failed this pass (ORCH-1475)
        # ids of the runs this keeper started itself, as GitHub named them at the start (ORCH-5297); kept in
        # the state between passes. Only these count as "the keeper's own run", never a branch name alone.
        self.own_runs: list[int] = []
        self.known_table = dict(known or {})
        self._bot_checked = False
        self.gh = shutil.which("gh") or "gh"
        self.secret_hit: dict | None = None  # the line the release text's secret check stopped at
        self._retry_left = float(RETRY_PASS_S)  # for the next tries of every read of this pass (ORCH-6088)
        self.unanswered: list[str] = []  # reads GitHub gave no answer to, after the last try
        self.asked: list[list[str]] = []  # the Merge cards of this pass, as their orch ask words
        self._live: dict[str, str | None] = {}  # what each server's health page named in this pass

    # ---- processes (gh and git with the bot's login when github.release_env is set)
    def _run(self, argv, cwd=None, timeout=120) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k not in TOKEN_VARS}
        adds_worktree = ("worktree", "add") in zip(argv, argv[1:], strict=False)
        if self.cfg.env is not None:
            if not self.cfg.env.is_file():
                raise Refused(
                    f"the bot login file is missing ({self.cfg.env}): the keeper does not write as you"
                )
            argv = ["/bin/sh", "-c", '. "$0" && exec "$@"', str(self.cfg.env), *argv]
            env = dict(os.environ)
        how = dict(cwd=cwd, text=True, encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL)
        try:
            if adds_worktree:
                return releaseworktree.run_tree(argv, timeout, **how)
            return subprocess.run(argv, capture_output=True, timeout=timeout, **how)
        except OSError as e:
            raise Refused(f"{Path(str(argv[0])).name} could not start: {e}") from None

    def _git(self, *args, timeout=120) -> subprocess.CompletedProcess:
        return self._run(["git", "-C", str(self.cfg.clone), *args], timeout=timeout)

    def bot_ok(self) -> None:
        """Before the first write: gh must act as the bot (github.release_bot), never as the owner."""
        if self._bot_checked or not self.cfg.bot:
            return
        r = self._gh_read(["api", "user", "--jq", ".login"])
        if (who := r.stdout.strip()) != self.cfg.bot:
            lost = r.returncode != 0 and isinstance(releasestart.failure("", r), NoAnswer)
            why = f"gh does not act as the bot {self.cfg.bot} (it is {who or 'nobody'}): no write"
            raise (NoAnswer if lost else Refused)(why)
        self._bot_checked = True

    def _gh_read(self, args: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
        """One gh call; a read that got no answer is made again after a pause (RETRY_PAUSES), while the pass
        has time left for it (RETRY_PASS_S). The last failure comes back as it is, so the caller judges it as
        it always did: not read, never "fine"."""
        tries, limit = 0, timeout
        while True:
            began, late, r = monotonic(), None, None
            try:
                r = self._run([self.gh, *args], timeout=limit)
            except subprocess.TimeoutExpired as e:
                late = e
            if tries:
                self._retry_left -= monotonic() - began
            if r is not None:
                err = r.stderr or ""
                if r.returncode == 0 or REFUSAL.search(err) or not NO_ANSWER.search(err):
                    return r
            read = is_read(args)
            pause = RETRY_PAUSES[tries] if read and tries < len(RETRY_PAUSES) else None
            if pause is None or self._retry_left - pause < RETRY_MIN_S:
                if read:
                    self.unanswered.append(" ".join(args[:2]))
                if late is not None:
                    raise late
                return r
            sleep(pause)
            self._retry_left -= pause
            limit = min(timeout, self._retry_left)
            tries += 1

    def no_answer_line(self) -> str | None:
        """One line on the reads of this pass that got no answer, also when tried again; None without any."""
        n = len(self.unanswered)
        if not n:
            return None
        what = ", ".join(sorted(set(self.unanswered)))
        return (
            f"GitHub gave no answer to {n} read{'s' if n > 1 else ''} (gh {what}), also when tried again; "
            "what depends on them waits for the next pass"
        )

    def _gh_json(self, args):
        r = self._gh_read(args)
        if r.returncode != 0:
            raise Refused(f"gh {' '.join(args[:3])}: {(r.stderr or r.stdout).strip()[:200]}")
        try:
            return json.loads(r.stdout or "null")
        except ValueError:
            raise Refused("gh gave an answer that is not JSON") from None

    def orch(self, args: list[str], inp: str | None = None) -> subprocess.CompletedProcess:
        """`orch <args>` in this workspace with gh's own login (the owner's: token variables dropped)."""
        env = {k: v for k, v in os.environ.items() if k not in TOKEN_VARS}
        return subprocess.run(
            [sys.executable, "-I", "-P", "-m", "orch", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            input=inp,
            env=env,
        )

    # ---- reads
    def green_develop(self) -> str | None:
        """The newest develop commit whose own push runs finished green (ORCH-314), judged job by job like any
        other run (known-red jobs and the roll-up do not count): every workflow of the after-merge set
        (github.release_after_merge, ORCH-1128), so a commit with one of them red, running or missing is never
        a release candidate. A newer push never cancels a whole develop run; a commit whose waiting phone
        suite another push replaced is not green (run_state, ORCH-6346). None when none of the last ten push
        runs is green."""
        first, *rest = self.cfg.after_merge
        known = self.known_red()
        seen: set[str] = set()
        for r in sorted(self.runs(first, "push"), key=lambda x: str(x.get("createdAt")), reverse=True):
            sha = r.get("headSha")
            if not sha or sha in seen:
                continue
            seen.add(sha)
            if all(run_state(self, wf, sha, None, ("push",), known)[0] == "green" for wf in (first, *rest)):
                return sha
        return None

    def heads(self) -> dict:
        """{"develop": sha, "green": sha|None, "main": sha, "unreleased": [{sha, at, subject, title}]} after a
        fetch. green = the last fully green develop commit; unreleased = the merges main does not have, up to
        green (a release is cut from green only). title is the pull request's own title: GitHub writes it as
        the first line of the merge commit's body."""
        if self.sim is not None:
            return {"green": self.sim["heads"]["develop"], **self.sim["heads"]}
        self._git("fetch", "-q", "origin", timeout=180)
        dev = self._git("rev-parse", "origin/develop").stdout.strip()
        main = self._git("rev-parse", "origin/main").stdout.strip()
        green = self.green_develop()
        if green and self._git("merge-base", "--is-ancestor", green, dev).returncode != 0:
            green = None  # not on develop's history any more
        lg = (
            self._git(
                "log",
                "--first-parent",
                "--merges",
                "--format=%H%x1f%cI%x1f%s%x1f%b%x1e",
                f"origin/main..{green}",
            ).stdout
            if green
            else ""
        )
        rows = []
        for rec in lg.split("\x1e"):
            p = rec.strip("\n").split("\x1f")
            if len(p) == 4:
                title = next((ln.strip() for ln in p[3].splitlines() if ln.strip()), "")
                rows.append({"sha": p[0], "at": p[1], "subject": p[2], "title": title})
        return {"develop": dev, "green": green, "main": main, "unreleased": rows}

    def open_release(self) -> dict | None:
        if self.sim is not None:
            return self.sim.get("open_release")
        rows = self._gh_json(
            [
                "pr",
                "list",
                "--repo",
                self.cfg.repo,
                "--base",
                "main",
                "--state",
                "open",
                "--json",
                "number,url,title,headRefName,headRefOid",
            ]
        )
        return rows[0] if rows else None

    def pr(self, num: int) -> dict:
        if self.sim is not None:
            return self.sim["prs"][str(num)]
        return self._gh_json(
            [
                "pr",
                "view",
                str(num),
                "--repo",
                self.cfg.repo,
                "--json",
                "number,url,state,isDraft,headRefOid,statusCheckRollup,mergedAt,body,title",
            ]
        )

    _PR_FIELDS = "number,title,url,headRefOid,isDraft,files"  # open pull requests (security check)

    def changes(self) -> list[dict]:
        """Every first-parent change on develop since main (after heads() fetched): {sha, files, pr, head,
        title, url}. files is git's full list with renames as both names; pr and head come from GitHub's merge
        line ("Merge pull request #N from ...", head = the second parent), else None. Only a hint: the
        security check confirms them with GitHub (pr_for_commit)."""
        if self.sim is not None:
            return list(self.sim.get("changes") or [])
        lg = self._git("log", "--first-parent", "--format=%H%x1f%P%x1f%s", "origin/main..origin/develop")
        if lg.returncode != 0:
            raise Refused("git log could not read what develop has since main")
        out = []
        for ln in lg.stdout.splitlines():
            p = ln.split("\x1f", 2)
            if len(p) != 3 or not re.fullmatch(r"[0-9a-f]{40}", p[0]) or not p[1].split():
                raise Refused("git log gave a change it could not read: the release waits")
            sha, parents, subject = p[0], p[1].split(), p[2]
            d = self._git("diff", "--no-renames", "--name-only", "-z", parents[0], sha)
            if d.returncode != 0:
                raise Refused(f"git diff could not read the change {sha[:8]}")
            m = MERGE_LINE.match(subject)
            pr = int(m[1]) if m and len(parents) == 2 else None
            out.append(
                {
                    "sha": sha,
                    "files": [x for x in d.stdout.split("\0") if x],
                    "pr": pr,
                    "head": parents[1] if pr else None,
                    "title": subject[:120],
                    "url": f"https://github.com/{self.cfg.repo}/pull/{pr}" if pr else None,
                }
            )
        return out

    def pr_for_commit(self, sha: str) -> dict:
        """The pull request GitHub merged as this very commit (a squash or rebase merge): {pr, head, title,
        url}, or {} when there is none."""
        if self.sim is not None:
            return dict((self.sim.get("pr_for_commit") or {}).get(sha) or {})
        rows = self._gh_json(["api", f"repos/{self.cfg.repo}/commits/{sha}/pulls"]) or []
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict) and r.get("merge_commit_sha") == sha and r.get("number"):
                return {
                    "pr": int(r["number"]),
                    "head": ((r.get("head") or {}).get("sha")),
                    "title": str(r.get("title") or "")[:120],
                    "url": r.get("html_url"),
                }
        return {}

    def pr_titles(self, nums: set[int]) -> dict[int, str]:
        """{number: title} of merged pull requests into develop (the members of queue groups, #2112), from
        one GitHub read of the newest merged ones. A read that fails or misses one leaves it out."""
        if not nums:
            return {}
        if self.sim is not None:
            got = self.sim.get("pr_titles") or {}
            return {n: str(got[str(n)]) for n in nums if str(n) in got}
        try:
            rows = self._gh_json(
                ["pr", "list", "--repo", self.cfg.repo, "--state", "merged", "--base", "develop"]
                + ["--limit", "300", "--json", "number,title"]
            )
        except (Refused, subprocess.TimeoutExpired, OSError, ValueError):
            return {}
        return {
            int(r["number"]): str(r.get("title") or "")
            for r in rows or []
            if isinstance(r, dict) and r.get("number") in nums
        }

    OPEN_PR_LIMIT = 1000

    def open_prs(self) -> list[dict]:
        """The open pull requests into develop, with their files (security check)."""
        if self.sim is not None:
            return list(self.sim.get("open_prs") or [])
        args = ["pr", "list", "--repo", self.cfg.repo, "--state", "open", "--base", "develop"]
        # gh pages through the list up to --limit; 60 skipped every open pull request beyond the newest 60
        prs = self._gh_json([*args, "--limit", str(self.OPEN_PR_LIMIT), "--json", self._PR_FIELDS]) or []
        for pr in prs:
            if isinstance(pr, dict) and not pr.get("isDraft"):
                self._old_names(pr)
        return prs

    def _old_names(self, pr: dict) -> None:
        """Give each renamed file of an open pull request its old path (previousPath), which gh's list leaves
        out: a file moved out of a security path still changes it (ORCH-5490). Asked only when a file was
        renamed and the list is whole. A file GitHub did not answer for keeps no previousPath, and the
        security check then counts it as matched."""
        files = pr.get("files")
        files = files if isinstance(files, list) else []
        moved = [f for f in files if isinstance(f, dict) and f.get("changeType") in secreview.MOVED]
        if not moved or len(files) >= secreview.TRUNCATED:  # a cut list counts as matched anyway
            return
        try:
            n = int(pr.get("number") or 0)
        except (TypeError, ValueError):
            return
        if n <= 0:
            return
        try:
            got = self._run(
                [self.gh, "api", "--paginate", f"repos/{self.cfg.repo}/pulls/{n}/files?per_page=100",
                 "--jq", ".[] | select(.previous_filename != null) | [.filename, .previous_filename] | @json"]
            )  # fmt: skip
        except (Refused, subprocess.SubprocessError):  # no answer: the files keep no old path
            return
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
        for f in moved:
            if str(f.get("path") or "") in old:
                f["previousPath"] = old[str(f.get("path") or "")]

    def security_verdicts(self) -> dict:
        if self.sim is not None:
            return dict(self.sim.get("security_verdicts") or {})
        return secreview.read_verdicts(self.root)

    # ---- ORCH-1591: what a new head changed since its reviewed head (secdelta.py), in the keeper's clone
    def _secgit(self, *args) -> tuple[int, str]:
        # git's own option for GIT_NO_REPLACE_OBJECTS=1; through `env` Windows lost the braces of ^{commit}
        r = self._run(["git", "--no-replace-objects", "-C", str(self.cfg.clone), *args], timeout=120)
        return r.returncode, r.stdout

    def _dev_tips(self) -> set[str] | None:
        if not hasattr(self, "_tips"):
            self._tips = secdelta.develop_tips(self._secgit) if self.cfg.clone else None
        return self._tips

    def _fetch_head(self, n: int, head: str) -> bool:
        """The commit in the clone (fetched from the pull request when missing); False when git has none."""
        if not secdelta.SHA.fullmatch(str(head or "")):
            return False
        if self._secgit("cat-file", "-e", f"{head}^{{commit}}")[0] == 0:
            return True
        self._secgit("fetch", "-q", "origin", f"+refs/pull/{int(n)}/head:refs/orch-security/{int(n)}")
        return self._secgit("cat-file", "-e", f"{head}^{{commit}}")[0] == 0

    def keep_check(self, n: int, reviewed: str, head: str, pats: tuple[str, ...]) -> dict:
        if self.sim is not None:
            return dict((self.sim.get("keep") or {}).get(f"{n}:{reviewed}:{head}") or {"kind": "full"})
        if not self.cfg.clone or not self._fetch_head(n, head) or not self._fetch_head(n, reviewed):
            return {"kind": "full", "why": "git could not get both commits"}
        return secdelta.keep_check(self._secgit, reviewed, head, pats, self._dev_tips())

    def builds_on(self, n: int, head: str, sha: str) -> bool:
        """Pull request #n's `head` has the commit `sha` in its history. Every doubt is a no."""
        if self.sim is not None:
            return [head, sha] in (self.sim.get("builds_on") or [])
        if not self.cfg.clone or not self._fetch_head(n, head) or not secdelta.SHA.fullmatch(sha):
            return False
        return self._secgit("merge-base", "--is-ancestor", sha, head)[0] == 0

    def group_steps(self, n: int, head: str, pats: tuple[str, ...]) -> list | None:
        if self.sim is not None:
            g = (self.sim.get("groups") or {}).get(str(n))
            return [tuple(x) for x in g] if g is not None else None
        if not self.cfg.clone or not self._fetch_head(n, head):
            return None
        return secdelta.group_steps(self._secgit, head, pats, self._dev_tips())

    def keep_verdict(self, n: int, rec: dict, expect: str | None) -> bool:
        """A kept OK for #n, only while #n's verdict is still the OK for `expect` (None: none needed)."""
        self.did.append(f"security-keep:#{n}")
        if self.sim is not None:
            self.sim.setdefault("security_verdicts", {})[str(n)] = rec
            return True
        if self.dry or self.root is None:
            return False
        return secreview.keep(self.root, n, rec, expect)

    def withdraw_kept(self, n: int, sha: str) -> None:
        self.did.append(f"security-withdraw:#{n}")
        if self.sim is not None:
            v = (self.sim.get("security_verdicts") or {}).get(str(n))
            if v and v.get("sha") == sha and v.get("kept_from"):
                self.sim["security_verdicts"].pop(str(n), None)
        elif not self.dry and self.root is not None:
            secreview.withdraw(self.root, n, sha)

    def call_state(self, n: int) -> dict:
        """The first-look call's own record for #n (seccall.py): {sha, pid, state, alive}."""
        if self.sim is not None:
            return dict((self.sim.get("calls") or {}).get(str(n)) or {})
        from orch import seccall

        return seccall.state(self.root, n) if self.root is not None else {}

    def start_call(self, root, tid: str, n: int, sha: str, since: str | None) -> str:
        from orch import seccall

        return seccall.spawn(root, tid, n, sha, since)

    def walk_call_state(self, n, walk: str) -> dict:
        """The walk script's own record for release n's walk (walkcall.py): {sha, pid, state, alive}."""
        if self.sim is not None:
            return dict((self.sim.get("walk_calls") or {}).get(f"{n}:{walk}") or {})
        from orch import walkcall

        return walkcall.state(self.root, int(n), walk) if self.root is not None else {}

    def start_walk_call(self, tid: str, n, walk: str, sha: str) -> str:
        """Starts the walk script on its own (ORCH-3321); when it cannot start, the helper walks."""

        def go():
            from orch import walkcall

            try:
                return walkcall.spawn(self.root, tid, int(n), walk, sha)
            except Exception as ex:  # noqa: BLE001 - the script could not start: the helper walks as before
                with contextlib.suppress(Refused, OSError, ValueError):
                    tickets.log(self.root, tid, f"The walk script did not start: {ex}"[:300], BY)
                return "helper: " + self._walk_helper(tid)

        got = self.act(f"walk-call:{walk} {tid}", go)
        return got or ("the walk script started" if self.sim is not None else "would start the walk script")

    def start_walk_helper(self, tid: str) -> str:
        got = self.act(f"walk-helper:{tid}", lambda: self._walk_helper(tid))
        return got or ("helper started" if self.sim is not None else "would start the helper")

    def _walk_helper(self, tid: str) -> str:
        from orch import walkcall

        return walkcall.start_helper(self.root, tid)

    def start_review_helper(self, tid: str) -> str:
        self.did.append(f"security-helper:{tid}")
        if self.sim is not None:
            return "helper started"
        if self.dry:
            return "would start the helper"
        try:
            secreview.start_helper(self.root, tid)
        except Exception as ex:  # noqa: BLE001 - busy, paused or no agent: the ticket waits in line
            return f"helper not started yet ({' '.join(str(ex).split())[:100]})"
        return "helper started"

    def required(self, branch: str) -> list[str] | None:
        """The required checks of `branch`'s rules ([] when it has none), None when GitHub did not say."""
        if self.sim is not None:
            return list(self.sim.get("required", {}).get(branch, []))
        try:
            rules = self._gh_json(["api", f"repos/{self.cfg.repo}/rules/branches/{branch}"])
        except Refused:
            return None
        if not isinstance(rules, list):
            return None
        return sorted(
            {
                c["context"]
                for r in rules
                if isinstance(r, dict) and r.get("type") == "required_status_checks"
                for c in (r.get("parameters") or {}).get("required_status_checks") or []
                if c.get("context")
            }
        )

    def last_release(self) -> int:
        if self.sim is not None:
            return int(self.sim.get("last_release", 0))
        rows = self._gh_json(
            [
                "pr",
                "list",
                "--repo",
                self.cfg.repo,
                "--base",
                "main",
                "--state",
                "all",
                "--limit",
                "30",
                "--json",
                "title",
            ]
        )
        nums = [int(m[1]) for r in rows or [] if (m := re.match(r"Release (\d+)", r.get("title") or ""))]
        return max(nums, default=0)

    def jobs(self, run_id, strict: bool = False) -> list[dict] | None:
        """The run's jobs; None when GitHub gave none. A read that failed is None too, unless `strict`: then
        it is Refused with what went wrong (a timeout says timeout), so a test run is never read as pending
        or as red as a whole because GitHub did not answer (ORCH-3381)."""
        if self.sim is not None:
            fail = self.sim.get("jobs_fail", {}).get(str(run_id))
            if fail:
                if strict:
                    raise Refused(fail)
                return None
            return self.sim.get("jobs", {}).get(str(run_id))
        try:
            d = self._gh_json(["run", "view", str(run_id), "--repo", self.cfg.repo, "--json", "jobs"])
        except subprocess.TimeoutExpired as e:
            if strict:
                raise Refused(
                    f"GitHub did not answer in {int(e.timeout or 0)} s for the jobs of run {run_id}"
                ) from None
            return None
        except Refused as e:
            if strict:
                raise Refused(f"GitHub could not give the jobs of run {run_id}: {e}") from None
            return None
        return d.get("jobs") if isinstance(d, dict) else None

    def urgent(self) -> set[int]:
        """Numbers of merged pull requests with the urgent label (recent ones)."""
        if self.sim is not None:
            return set(self.sim.get("urgent", []))
        rows = self._gh_json(
            [
                "pr",
                "list",
                "--repo",
                self.cfg.repo,
                "--state",
                "merged",
                "--base",
                "develop",
                "--label",
                URGENT_LABEL,
                "--limit",
                "30",
                "--json",
                "number",
            ]
        )
        return {int(r["number"]) for r in rows or []}

    def fixes(self) -> list[dict]:
        """Recently merged pull requests into develop labelled "fix for release N": {number, release, sha,
        head, title, url}. sha = the commit GitHub says merged it: a merge-queue group's merge commit
        when it was merged inside a group, so never shipped as a whole; head = the pull request's own last
        commit, the one that was reviewed (ORCH-786)."""
        if self.sim is not None:
            return list(self.sim.get("fixes") or [])
        rows = self._gh_json(
            [
                "pr",
                "list",
                "--repo",
                self.cfg.repo,
                "--state",
                "merged",
                "--base",
                "develop",
                "--limit",
                "30",
                "--json",
                "number,title,url,labels,mergeCommit,headRefOid",
            ]
        )
        out = []
        for r in rows or []:
            n = fix_target(r.get("labels"))
            sha = str((r.get("mergeCommit") or {}).get("oid") or "")
            head = str(r.get("headRefOid") or "")
            if n is not None and re.fullmatch(r"[0-9a-f]{40}", sha) and re.fullmatch(r"[0-9a-f]{40}", head):
                out.append(
                    {
                        "number": int(r["number"]),
                        "release": n,
                        "sha": sha,
                        "head": head,
                        "title": r.get("title") or "",
                        "url": r.get("url") or "",
                    }  # fmt: skip
                )
        return out

    def fix_count(self, n: int) -> int:
        """How many fix releases of release n exist already (Release 33.1, 33.2 ... into main)."""
        if self.sim is not None:
            return int((self.sim.get("fix_count") or {}).get(str(n), 0))
        rows = self._gh_json(
            [
                "pr",
                "list",
                "--repo",
                self.cfg.repo,
                "--base",
                "main",
                "--state",
                "all",
                "--limit",
                "30",
                "--json",
                "title",
            ]  # fmt: skip
        )
        got = [
            int(m[1]) for r in rows or [] if (m := re.match(rf"Release {n}\.(\d+)\b", r.get("title") or ""))
        ]
        return max(got, default=0)

    def last_release_at(self) -> datetime | None:
        if self.sim is not None:
            return ts(self.sim.get("last_release_at"))
        rows = self._gh_json(
            [
                "pr",
                "list",
                "--repo",
                self.cfg.repo,
                "--base",
                "main",
                "--state",
                "merged",
                "--limit",
                "1",
                "--json",
                "mergedAt",
            ]
        )
        return ts(rows[0]["mergedAt"]) if rows else None

    def exceptions(self) -> dict[str, dict]:
        """The named exceptions a person recorded: {check: {ticket, until, why, by, at}}."""
        if self.sim is not None:
            return dict(self.sim.get("exceptions") or {})
        return _read_json(self.cfg.exceptions_path)

    def record_exception(self, check: str, entry: dict) -> None:
        """A named exception the keeper records itself for a fix ticket (ORCH-178, owner 20 Nov)."""
        self.did.append(f"exception:{check}")
        if self.sim is not None:
            self.sim.setdefault("exceptions", {})[check] = entry
            return
        if self.dry:
            return
        data = _read_json(self.cfg.exceptions_path)
        data[check] = entry
        self.cfg.run_dir.mkdir(parents=True, exist_ok=True)
        runs._atomic(self.cfg.exceptions_path, json.dumps(data, indent=1) + "\n")

    def walk_results(self) -> dict[str, dict]:
        """{release number: {walk: {verdict, line, at, by}}} as the walk helpers recorded them."""
        if self.sim is not None:
            return dict(self.sim.get("walk_results") or {})
        return _read_json(self.cfg.walks_path)

    def known_red(self) -> dict[str, str]:
        """{check name: "<ticket>[, until <date>]"} of checks that may be red: a recorded exception until its
        end date, or a --known-red job, each only while its ticket is not done yet."""
        table = self.sim.get("known_red", self.known_table) if self.sim is not None else self.known_table
        status = {t.get("key"): t.get("status") for t in self.tickets()}
        status.update({t.get("id"): t.get("status") for t in self.tickets()})
        today = now().date().isoformat()

        def holds(key: str, until) -> bool:
            return (status.get(key) or "open") not in DONE and not (until and str(until) < today)

        rows: dict[str, tuple[str, str | None]] = {job: (key, None) for job, key in table.items()}
        for check, e in self.exceptions().items():
            if not (isinstance(e, dict) and e.get("ticket")):
                continue
            # ORCH-2399: an exception that ended (its date passed, or its ticket is done) never takes the
            # place of a --known-red flag for the same job; release 52 was judged red and reset over one
            if check in rows and not holds(str(e["ticket"]), e.get("until")):
                continue
            rows[check] = (str(e["ticket"]), e.get("until"))
        return {
            job: key + (f", until {until}" if until else "")
            for job, (key, until) in rows.items()
            if holds(key, until)
        }

    def winvm_results(self) -> list[tuple[str, str]]:
        """[(sha, state)] of the status 'windows (winvm)' on the newest develop commits, newest first, only
        the commits that have one (ORCH-1127: e2e/winvm/dispatch.py posts it). One GraphQL call."""
        if self.sim is not None:
            return [tuple(x) for x in self.sim.get("winvm", [])]
        owner, name = self.cfg.repo.split("/", 1)
        q = (
            'query($o:String!,$n:String!){repository(owner:$o,name:$n){ref(qualifiedName:"refs/heads/develop")'
            "{target{... on Commit{commits:history(first:60){nodes{oid status{context(name:"
            + json.dumps(WINVM_CONTEXT)
            + "){state}}}}}}}}}"
        )
        d = self._gh_json(["api", "graphql", "-f", f"query={q}", "-F", f"o={owner}", "-F", f"n={name}"])
        nodes = ((((d or {}).get("data") or {}).get("repository") or {}).get("ref") or {}).get("target") or {}
        out = []
        for n in (nodes.get("commits") or {}).get("nodes") or []:  # alias: GitHub's commit list
            c = (n.get("status") or {}).get("context") if n.get("status") else None
            if c and c.get("state"):
                out.append((n["oid"], str(c["state"]).lower()))
        return out

    def runs(self, workflow: str, event: str, branch: str = "develop") -> list[dict]:
        """Runs of one event only: merge bursts push the nightly run far down an unfiltered list. `branch` is
        develop, or the release's test branch for the runs the keeper dispatched (ORCH-1475). A manual run
        named "(nightly)" is the nightly an orch repeat starts in place of GitHub's late cron (ORCH-2792,
        ORCH-3132): it counts as a schedule run, never as a manual one."""
        if self.sim is not None:
            return [
                as_nightly(r)
                for r in self.sim.get("runs", {}).get(workflow, [])
                if r.get("headBranch", branch) == branch
            ]
        if event == "schedule":
            return self._runs(
                workflow, "schedule", branch
            ) + [  # 30: other manual runs never hide the nightly
                as_nightly(r)
                for r in self._runs(workflow, "workflow_dispatch", branch, 30)
                if is_orch_nightly(r)
            ]
        rows = self._runs(workflow, event, branch)
        return [r for r in rows if not is_orch_nightly(r)] if event == "workflow_dispatch" else rows

    def _runs(self, workflow: str, event: str, branch: str, limit: int = 10) -> list[dict]:
        return (
            self._gh_json(
                [
                    "run",
                    "list",
                    "--repo",
                    self.cfg.repo,
                    "--workflow",
                    workflow,
                    "--branch",
                    branch,
                    "--event",
                    event,
                    "--limit",
                    str(limit),
                    "--json",
                    "databaseId,headSha,event,status,conclusion,createdAt,url,attempt,displayTitle",
                ]
            )
            or []
        )

    def hit_time_limit(self, job_id) -> bool:
        """GitHub stopped the job at its timeout-minutes (its annotation on the job's check run says so)."""
        if self.sim is not None:
            return str(job_id) in {str(x) for x in self.sim.get("time_limit", [])}
        try:
            notes = self._gh_json(["api", f"repos/{self.cfg.repo}/check-runs/{int(job_id)}/annotations"])
        except (Refused, ValueError, TypeError):
            return False
        return any(TIME_LIMIT_RE.search(str(a.get("message") or "")) for a in notes or [])

    def all_passed(self, job_id) -> bool:
        """The job's log holds pytest's closing line with passed tests and none failed (ORCH-1050: Windows
        part 12 printed '438 passed, 62 skipped in 876.38s' and was still killed at 15m0s). A part stopped
        before that line proves nothing: -q shows a failure only as an F until the end. GitHub gives the log
        once the whole run finished."""
        if self.sim is not None:
            return str(job_id) in {str(x) for x in self.sim.get("passed_log", [])}
        r = self._gh_read(["run", "view", "--repo", self.cfg.repo, "--job", str(int(job_id)), "--log"])
        log = r.stdout or ""
        return r.returncode == 0 and bool(PASSED_RE.search(log)) and not FAILED_TEST_RE.search(log)

    def run_done(self, run_id) -> bool:
        if self.sim is not None:
            return str(run_id) not in {str(x) for x in self.sim.get("running_runs", [])}
        try:
            d = self._gh_json(["run", "view", str(int(run_id)), "--repo", self.cfg.repo, "--json", "status"])
        except (Refused, ValueError, TypeError):
            return False
        return isinstance(d, dict) and d.get("status") == "completed"

    def rerun(self, run_id) -> None:
        """Runs the failed (and time-limit cancelled) jobs of one run again: a new attempt of the same run."""

        def go():
            self.bot_ok()
            r = self._run([self.gh, "run", "rerun", str(int(run_id)), "--failed", "--repo", self.cfg.repo])
            if r.returncode != 0:
                raise Refused(f"rerun {run_id}: {(r.stderr or r.stdout).strip()[:200]}")

        self.act(f"rerun:{run_id}", go)

    # ---- a job hung past its time limit (ORCH-3395, cihang.py)
    def cancel_run(self, run_id, force: bool = False) -> bool:
        """Cancels one run; `force` uses GitHub's force-cancel, for a run a plain cancel did not stop (a lost
        runner). False when GitHub refused it (the refusal stays in the log; the next pass tries again)."""

        def go():
            self.bot_ok()
            if force:
                argv = [
                    self.gh,
                    "api",
                    "-X",
                    "POST",
                    f"repos/{self.cfg.repo}/actions/runs/{int(run_id)}/force-cancel",
                ]
            else:
                argv = [self.gh, "run", "cancel", str(int(run_id)), "--repo", self.cfg.repo]
            r = self._run(argv)
            if r.returncode != 0:
                raise Refused(f"cancel {run_id}: {(r.stderr or r.stdout).strip()[:200]}")

        try:
            self.act(f"{'force-cancel' if force else 'cancel'}:{run_id}", go)
        except Refused:
            self.did[-1] += " failed"
            return False
        return True

    def run_info(self, run_id) -> dict | None:
        """One run as the run list gives it; None when GitHub gave nothing."""
        if self.sim is not None:
            for rows in (self.sim.get("runs") or {}).values():
                for r in rows:
                    if str(r.get("databaseId")) == str(run_id):
                        return r
            return None
        try:
            d = self._gh_json(
                [
                    "run",
                    "view",
                    str(int(run_id)),
                    "--repo",
                    self.cfg.repo,
                    "--json",
                    "databaseId,headSha,event,status,conclusion,createdAt,url,attempt",
                ]
            )
        except (Refused, ValueError, TypeError, subprocess.TimeoutExpired):
            return None
        return d if isinstance(d, dict) else None

    def workflow_file(self, sha: str, path: str) -> str | None:
        """A file's text at commit `sha` in the clone; None when the clone lacks it (never another commit's
        file: a limit lowered since would cancel early; None means GitHub's default limit)."""
        if self.sim is not None:
            return (self.sim.get("workflow_files") or {}).get(path)
        if self.cfg.clone is None or not re.fullmatch(r"[0-9a-f]{7,40}", sha or ""):
            return None
        r = self._git("show", f"{sha}:{path}")
        return r.stdout if r.returncode == 0 else None

    def tickets(self) -> list[dict]:
        if self.sim is not None:
            return self.sim.get("tickets", [])
        return [{k: t.get(k) for k in TICKET_FIELDS} for t in tickets.list_all(self.root)]

    def ticket(self, ref: str) -> dict:
        if self.sim is not None:
            return self.sim.get("ticket", {}).get(ref, {})
        try:
            return tickets.load(self.root, tickets.resolve(self.root, ref))
        except (Refused, OSError, ValueError):
            return {}

    def changed(self, old: str, new: str, paths: list[str]) -> list[str]:
        if self.sim is not None:
            return [f for f in self.sim.get("changed", []) if f.startswith(tuple(paths))]
        if not paths:
            return []
        r = self._git("diff", "--name-only", old, new, "--", *paths)
        return [x for x in r.stdout.splitlines() if x.strip()]

    def companion_tag(self) -> str | None:
        """The newest companion-vX.Y.Z tag of the clone after a fetch of the tags; None when there is none."""
        if self.sim is not None:
            return self.sim.get("companion_tag")
        self._git("fetch", "-q", "--tags", "origin", timeout=180)  # a refused fetch keeps the tags it has
        tags = [t for t in self._git("tag", "-l", "companion-v*").stdout.split() if COMPANION_TAG.match(t)]
        return max(tags, key=companion_version, default=None)

    def companion_log(self, tag: str, sha: str) -> list[str]:
        """Commit subjects that touched companion/ after `tag` up to `sha`: the change list when the pull
        requests cannot be named (a tag off develop's history)."""
        if self.sim is not None:
            return list(self.sim.get("companion_log") or [])
        r = self._git("log", "--no-merges", "--format=%s", f"{tag}..{sha}", "--", COMPANION_DIR)
        return [x.strip() for x in r.stdout.splitlines() if x.strip()]

    def deployed(self) -> dict:
        """{"relay": {"sha", "at", "by"}, ...}: the commit each server last went to production from.
        Written by `orch github release-deployed` (the deploy helper and a hand deploy) and by the owner's
        "Already deployed" answer. A server that does not report its own version is known only by this
        record."""
        if self.sim is not None:
            return self.sim.get("deployed", {})
        try:
            p = self.cfg.deployed_path
            data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def live_commit(self, part: str) -> str | None:
        """The commit the server's health page names, as the clone knows it; None without a page, without an
        answer or for a commit the clone does not have."""
        if part not in self._live:
            url = self.cfg.health.get(part)
            if self.sim is not None:
                got = self.sim.get("health", {}).get(part)
            else:
                got = releasehandover.read_commit(url) if url else None
                if got:
                    r = self._git("rev-parse", "--verify", "-q", f"{got}^{{commit}}")
                    got = r.stdout.strip() if r.returncode == 0 else None
            self._live[part] = got
        return self._live[part]

    def _contains(self, newer: str, older: str) -> bool:
        if self.sim is not None:
            return older in self.sim.get("older", {}).get(newer, [])
        return self._git("merge-base", "--is-ancestor", older, newer).returncode == 0

    def _same_program(self, part: str, sha: str, release_sha: str) -> bool:
        if self.sim is not None:
            return sha == release_sha or sha in self.sim.get("same_tree", {}).get(part, [])
        return self._git("diff", "--quiet", sha, release_sha, "--", *built_from(part)).returncode == 0

    def running(self, part: str, release_sha: str) -> dict | None:
        """The deploy record of `part` when production already runs the release's program: every file it is
        built from is the same (`built_from`), not only its own folder (ORCH-5182). A server whose health
        page names a known commit is believed over the record, and one that is newer than the release counts
        too: an older program is never asked to be installed over it."""
        if live := self.live_commit(part):
            if self._same_program(part, live, release_sha) or self._contains(live, release_sha):
                return {"sha": live, "by": "health page"}
            return None
        rec = self.deployed().get(part)
        if not isinstance(rec, dict) or not rec.get("sha"):
            return None
        return rec if self._same_program(part, rec["sha"], release_sha) else None

    def built_run(self, part: str, sha: str) -> dict | None:
        """The newest run that built the program of this release (no local build): a ci push run on develop or
        main (green "<part> / test" job), or the build-only run (PROGRAMS, green "<part>" job) the keeper
        started itself (`own_runs`) on the release's test branch; on the release commit or one before it; with
        every file the program is built from (`built_from`) equal to the release's; its artifact still kept.
        A run somebody started by hand never counts, whatever its files or its branch's name say (ORCH-5166,
        ORCH-5297). Nor does the keeper's own ci test run: its jobs restore caches kept per branch name, which
        whoever may push can fill first. A develop or main run restores only what develop and main saved. The
        run as a whole may be cancelled or red in another part."""
        if self.sim is not None:
            return self.sim.get("built", {}).get(part)
        rows: list[tuple[dict, str]] = []  # (run, the job that built the program)
        lists = [
            ("ci.yml", f"{part} / test", ["--event", "push", "--branch", "develop"]),
            ("ci.yml", f"{part} / test", ["--event", "push", "--branch", "main"]),
        ]
        if self.own_runs:
            lists.append((PROGRAMS, part, ["--event", "workflow_dispatch"]))
        for wf, job, flt in lists:
            rows += [
                (r, job)
                for r in self._gh_json(
                    [
                        "run",
                        "list",
                        "--repo",
                        self.cfg.repo,
                        "--workflow",
                        wf,
                        "--status",
                        "completed",
                        *flt,
                        "--limit",
                        "50",
                        "--json",
                        "databaseId,headSha,headBranch,event,createdAt,url",
                    ]
                )
                or []
            ]
        tried = 0
        for r, job in sorted(rows, key=lambda x: str(x[0].get("createdAt") or ""), reverse=True):
            if not release_build_run(r, sha, self.own_runs):
                continue
            if self._git("merge-base", "--is-ancestor", r["headSha"], sha).returncode != 0:
                continue  # 1 = not the release commit or one before it, 128 = commit not here
            d = self._git("diff", "--quiet", r["headSha"], sha, "--", *built_from(part))
            if d.returncode != 0:  # 1 = a file the program is built from differs
                continue
            tried += 1
            if tried > 10:
                break
            if not any(
                j.get("name") == job and j.get("conclusion") == "success"
                for j in self.jobs(r["databaseId"]) or []
            ):
                continue
            try:
                arts = self._gh_json(
                    ["api", f"repos/{self.cfg.repo}/actions/runs/{r['databaseId']}/artifacts"]
                )
            except Refused:
                continue
            if any(
                a.get("name") == f"orch-{part}-linux-x86_64" and not a.get("expired")
                for a in (arts or {}).get("artifacts") or []
            ):
                return r
        return None

    def fetch_built(self, part: str, run_id, dest: Path, commit: str = "") -> dict:
        """Download the artifact into `dest` (only the keeper's own folder): {"path", "sha256", "linux",
        "commit"}. "commit" says the program names `commit` (its run's) as the commit it was built from:
        the 8 letters `--version` prints. The keeper reads them in the file; it cannot start a Linux
        program on this computer."""
        if self.sim is not None:
            return self.sim.get("fetched", {}).get(part, {})
        if dest.exists():
            shutil.rmtree(dest)  # our own staging folder of this very release: a fresh copy
        dest.mkdir(parents=True)
        r = self._run(
            [
                self.gh,
                "run",
                "download",
                str(run_id),
                "--repo",
                self.cfg.repo,
                "-n",
                f"orch-{part}-linux-x86_64",
                "-D",
                str(dest),
            ],
            timeout=600,
        )
        if r.returncode != 0:
            raise Refused(f"download: {(r.stderr or r.stdout).strip()[:200]}")
        binp = dest / f"orch-{part}"
        if not binp.is_file():
            raise Refused(f"the artifact has no orch-{part} program")
        binp.chmod(0o755)
        data = binp.read_bytes()
        return {
            "path": str(binp),
            "sha256": hashlib.sha256(data).hexdigest(),
            "linux": is_linux_x86_64(data[:20]),
            "commit": names_commit(data, commit),
        }

    def prod_sha(self, part: str) -> str | None:
        """sha256 of the program production runs now (read only, over ssh); None when it cannot be read."""
        if self.cfg.deploy_by:
            return None  # another workspace installs: no server key here, nothing over ssh
        if self.sim is not None:
            return self.sim.get("prod_sha", {}).get(part)
        key, host = self.cfg.deploy_key, self.cfg.deploy_host
        if not host or key is None or not key.is_file():
            return None
        try:
            r = subprocess.run(
                [
                    "ssh",
                    "-i",
                    str(key),
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=10",
                    host,
                    f"sha256sum /opt/orch/bin/orch-{part}",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        m = re.match(r"([0-9a-f]{64})\s", r.stdout or "")
        return m[1] if r.returncode == 0 and m else None

    def host_problem(self, parts: list[str]) -> str | None:
        """Before the deploy card (#2060): the deploy host answers over ssh and runs the service of each part
        (systemctl is-active orch-<part>). One plain sentence when not, else None. No deploy host set: not
        checked (the deploy helper finds the server itself), nor when another workspace installs."""
        if self.cfg.deploy_by:
            return None
        if self.sim is not None:
            return self.sim.get("host_problem")
        key, host = self.cfg.deploy_key, self.cfg.deploy_host
        if not host or not parts:
            return None
        fix = "check github.release_deploy_host and github.release_deploy_key"
        fix += ", or set github.release_deploy_by when another workspace installs"
        if key is None or not key.is_file():
            return f"the deploy key for {host} is not there: {fix}"
        try:
            r = subprocess.run(
                ["ssh", "-i", str(key), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host]
                + ["systemctl is-active " + " ".join(f"orch-{x}" for x in parts)],
                capture_output=True,
                text=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
            )
        except (subprocess.TimeoutExpired, OSError):
            return f"the deploy host {host} does not answer over ssh: {fix}"
        if r.returncode == 255:
            return f"the deploy host {host} does not answer over ssh: {fix}"
        states = (r.stdout or "").split()
        off = [
            f"orch-{x} is {s}"
            for x, s in zip(parts, states + ["unknown"] * len(parts), strict=False)
            if s != "active"
        ]
        if off:
            return (
                f"the deploy host {host} does not run the service ({', '.join(off)}): check that "
                "github.release_deploy_host points at the server that runs it now"
            )
        return None

    def needs_person(self, old: str, new: str, part: str) -> list[str]:
        """What in `part/` between two commits a deploy must look at: new ORCH_ settings, data (schema,
        migration, sql) and service files. Plain lines; [] when nothing."""
        if self.sim is not None:
            return list(self.sim.get("needs_person", {}).get(part, []))
        names = [
            x
            for x in self._git("diff", "--name-only", old, new, "--", f"{part}/").stdout.splitlines()
            if x.strip()
        ]
        return needs_lines(part, names, self._git("diff", "-U0", old, new, "--", f"{part}/src").stdout)

    def drop_old_stages(self, part: str) -> None:
        d0 = self.cfg.stage_dir
        if self.sim is not None or self.dry or not d0.is_dir():
            return
        # a fix release is numbered 33.1: its folder counts too, newer than release 33's
        name = re.compile(rf"{re.escape(part)}-r(\d+)(?:\.(\d+))?")
        mine = sorted(
            (d for d in d0.iterdir() if d.is_dir() and name.fullmatch(d.name)),
            key=lambda d: tuple(int(x or 0) for x in name.fullmatch(d.name).groups()),
            reverse=True,
        )
        for d in mine[KEEP_STAGED:]:
            shutil.rmtree(d)  # a folder the keeper made itself, by its own name

    # ---- writes (recorded; skipped on dry run and in a simulation)
    def act(self, what: str, fn=None):
        self.did.append(what)
        if self.sim is not None:
            return self.sim.get("results", {}).get(what.split(":")[0])
        if self.dry or fn is None:
            return None
        return fn()

    def test_branch(self, n, sha: str) -> str:
        """Pushes branch release-test/<n>-<sha8> at `sha` (the commit the release is cut from) and returns its
        name: the full-signal runs are dispatched on it, so they run on exactly that commit (ORCH-1475). A
        plain push of a new branch (never a force push); the same name at the same commit is a no-op."""
        br = f"{TEST_BRANCH}{n}-{sha[:8]}"

        def go():
            self.bot_ok()
            r = self._git("push", "-q", "origin", f"{sha}:refs/heads/{br}", timeout=180)
            if r.returncode != 0:
                raise Refused(f"push {br}: {(r.stderr or r.stdout).strip()[:200]}")

        self.act(f"test-branch:{br}", go)
        return br

    def drop_test_branch(self, br: str | None) -> None:
        """Deletes the release's test branch once its runs were judged. A deletion that fails is kept in
        `left_branches`; pass_once stores them and tries again on the next pass. Gone already counts as
        done."""
        if not br or not br.startswith(TEST_BRANCH):
            return

        def go():
            self.bot_ok()
            r = self._git("push", "-q", "origin", "--delete", br, timeout=180)
            if r.returncode != 0 and "remote ref does not exist" not in (r.stderr or ""):
                raise Refused(f"delete {br}: {(r.stderr or r.stdout).strip()[:200]}")

        try:
            self.act(f"drop-test-branch:{br}", go)
        except (Refused, subprocess.TimeoutExpired, OSError):
            self.left_branches.append(br)

    def dispatch(self, workflow: str, extra: list[str], ref: str = "develop") -> int | None:
        """Starts one full-signal workflow on `ref`: the release's test branch, so the run is on the very
        commit the keeper then waits for (ORCH-1475). Returns the id of the run GitHub made for this very
        start (gh prints its address) and keeps it in `own_runs`: the only proof later that a run on the
        test branch is the keeper's own (ORCH-5297). None when gh did not name it: that run then never
        counts as the keeper's."""
        self.dispatched.append((workflow, ref))

        def go():
            self.bot_ok()
            r = self._run(
                [self.gh, "workflow", "run", workflow, "--repo", self.cfg.repo, "--ref", ref, *extra]
            )
            if r.returncode != 0:
                raise releasestart.failure(f"dispatch {workflow}", r)
            return started_run(r.stdout or "", self.cfg.repo)

        rid = self.act(f"dispatch:{workflow}", go)
        if isinstance(rid, int) and not isinstance(rid, bool):
            self.own_runs.append(rid)
            return rid
        return None

    def start_programs(self, sha: str, ref: str, extra: list[str] | None = None) -> str | None:
        """Starts the build-only run (PROGRAMS) of the server programs on the release's test branch, when this
        workspace deploys servers and the commit has that workflow. A line when it could not be started: the
        tests go on, and only a develop or main run can then give the program."""
        if not self.cfg.servers:
            return None
        if self.sim is not None:
            there = bool(self.sim.get("programs"))
        else:
            there = self._git("cat-file", "-e", f"{sha}:.github/workflows/{PROGRAMS}").returncode == 0
        if not there:
            return None
        try:
            self.dispatch(PROGRAMS, list(extra or ()), ref)
        except NoAnswer:
            raise  # releasestart tries again
        except (Refused, OSError) as e:
            return f"the build of the server programs did not start: {str(e)[:160]}"
        return None

    def new_ticket(
        self,
        parent: str,
        title: str,
        note: str,
        done_when: str,
        priority: str = "high",
        over_limit: bool = False,
        start: bool = True,
        small: bool = False,
    ) -> str | None:
        """`small`: orch's own routine ticket (modelpick.HINT): its helper starts on Sonnet and moves up when
        the work turns hard (ORCH-3320)."""

        def go():
            fields = {"note": note[:4000], "done_when": done_when}
            if small:
                fields[modelpick.HINT] = "small"
            try:
                pid = tickets.resolve(self.root, parent)
                t = tickets.create(self.root, title[:200], BY, parent=pid, fields=fields)
            except Refused as e:
                return f"not opened ({e})"
            if start:
                with contextlib.suppress(Exception):  # busy, paused or no agent: the ticket waits in line
                    runs.start(self.root, t["id"], BY, priority=priority, over_limit=over_limit)
            return str(t.get("key") or t["id"])

        got = self.act(f"ticket:{title}", go)
        if isinstance(got, str) and got.startswith("not opened"):
            self.did[-1] += " failed"  # act lists a step before it runs: no "opened" for a refusal
        return got or (None if self.sim is None else "t_sim")

    def ticket_of_run(self, run_: dict, role: str) -> dict | None:
        """The open ticket about this red run, whoever made it (redrun, ORCH-6343)."""
        gh = self._gh_read if self.sim is None else self.sim.get("gh")
        if gh is None or not self.cfg.repo:
            return None
        from orch import devexpert

        late = devexpert.missed_tickets(devexpert.read_state(self.root))
        skip = {role, *redrun.role_tickets(self.root), *late}
        return redrun.open_ticket(self.tickets(), run_.get("databaseId"), self.cfg.repo, gh, skip=skip)

    def link_run(self, ticket: dict, run_: dict) -> None:
        def go():
            with contextlib.suppress(Refused, OSError, ValueError):
                redrun.add_run(self.root, ticket, run_.get("databaseId"), str(run_["url"]), BY)

        self.act(f"link:{run_['url']}", go)

    def record_deployed(self, parts: list[str], sha: str, by: str) -> None:
        def go():
            data = self.deployed()
            for part in parts:
                data[part] = {"sha": sha, "at": now().isoformat(timespec="seconds"), "by": by}
            self.cfg.run_dir.mkdir(parents=True, exist_ok=True)
            runs._atomic(self.cfg.deployed_path, json.dumps(data, indent=1) + "\n")

        self.act(f"deployed:{' and '.join(parts)} {sha[:8]}", go)

    def note(self, ref: str, text: str) -> None:
        def go():
            with contextlib.suppress(Refused, OSError):
                tickets.log(self.root, tickets.resolve(self.root, ref), text[:NOTE_MAX], BY)

        self.act(f"note:{text[:80]}", go)

    def ask(self, args: list[str]):
        """A question on the role ticket through `orch ask` (the same card a helper makes)."""
        if self.sim is not None and "ask" in self.sim:
            return SimpleNamespace(**self.sim["ask"])
        return self.orch(["ask", *args, "--by", BY])

    def itself(self, ref: str, line: str, taken: str, back: str, facts: list[str]) -> str | None:
        """ORCH-4904: one line on the role ticket about what the keeper did without asking, with the way back
        only a person takes (tickets.did_itself). Its question id; None in a dry run. May raise Refused."""
        if self.sim is not None:
            return f"q_line{len(self.did)}"
        if self.dry:
            return None
        tid = tickets.resolve(self.root, ref)
        return tickets.did_itself(self.root, tid, line, taken, back, BY, facts=facts, stays=True)["id"]

    def itself_over(self, ref: str, qid: str, why: str) -> None:
        self.did.append(f"line-over:{qid}")
        if self.sim is None and not self.dry:
            with contextlib.suppress(Refused, OSError, ValueError):
                tickets.itself_over(self.root, tickets.resolve(self.root, ref), qid, why, BY)

    def secret_free(self, text: str) -> bool:
        return not secret_lines(text, self.root)

    def cut(self, n: int, sha: str, body: str) -> dict | None:
        """Branch + worktree + merge main (ours) + push + pull request. Returns {"number", "url", "wt"}."""
        br = f"release/part{n}-{now().astimezone().strftime('%m%d')}"
        wt = (self.cfg.worktrees or Path(".")) / f"release-{n}"

        made: dict[str, bool] = {}  # what this cut made, so a refused cut removes only that (ORCH-1000)

        def go():
            self.bot_ok()
            if (
                not releaseworktree.drop_leftover(self, wt, releaseworktree.release_branch(str(n)))
                and wt.exists()
            ):
                raise Refused(f"{wt} exists already: look at it, remove it by its path")
            try:
                return attempt()
            except (Refused, subprocess.TimeoutExpired, OSError):
                self._undo_cut(wt, br, made)
                raise

        def attempt():
            self.secret_hit = None
            wt.parent.mkdir(parents=True, exist_ok=True)
            had_branch = self._git("rev-parse", "-q", "--verify", f"refs/heads/{br}").returncode == 0
            for argv in (
                ["-C", str(self.cfg.clone), "worktree", "add", "-q", str(wt), "-b", br, sha],
                [
                    "-C",
                    str(wt),
                    "merge",
                    "-q",
                    "-s",
                    "ours",
                    "--no-edit",
                    "-m",
                    f"Release {n}: merge main (ours) - tree equals develop",
                    "origin/main",
                ],
            ):
                if argv[2] == "worktree":
                    r = releaseworktree.add(self, argv, wt, br, had_branch, made)
                else:
                    r = self._run(["git", *argv])
                if r.returncode != 0:
                    raise Refused(f"git {argv[2]}: {(r.stderr or r.stdout).strip()[:200]}")
            if self._run(["git", "-C", str(wt), "diff", "--quiet", sha, "HEAD"]).returncode != 0:
                raise Refused("release tree differs from develop: stop")
            hits = secret_lines(body, self.root)
            if hits:
                self.secret_hit = hits[0]
                more = f" (and {len(hits) - 1} more)" if len(hits) > 1 else ""
                h0 = hits[0]
                raise Refused(
                    f"line {h0['line']} of the release text looks like it holds {h0['words']}{more}: "
                    f"{h0['shown']}"
                )
            seen = self._run(["git", "-C", str(wt), "ls-remote", "--heads", "origin", br], timeout=120)
            if seen.returncode != 0 or seen.stdout.strip():
                raise Refused(
                    f"the branch {br} is on GitHub already (or GitHub could not be read): look at it"
                )
            r = self._run(["git", "-C", str(wt), "push", "-q", "-u", "origin", br], timeout=300)
            if r.returncode != 0:
                raise Refused(f"push: {(r.stderr or r.stdout).strip()[:200]}")
            made["pushed"] = True  # only a branch this cut put there (checked just before)
            r = self._run(
                [
                    self.gh,
                    "pr",
                    "create",
                    "--repo",
                    self.cfg.repo,
                    "--base",
                    "main",
                    "--head",
                    br,
                    "--title",
                    f"Release {n}: develop {sha[:8]} -> main",
                    "--body",
                    body,
                ]
            )
            if r.returncode != 0:
                raise Refused(f"pr create: {(r.stderr or r.stdout).strip()[:200]}")
            url = r.stdout.strip().splitlines()[-1]
            return {"number": int(url.rsplit("/", 1)[1]), "url": url, "wt": str(wt), "branch": br}

        got = self.act(f"cut:release {n} from {sha[:8]}", go)
        if got is None and self.sim is not None:
            got = {
                "number": 9000 + n,
                "url": f"https://github.com/{self.cfg.repo}/pull/{9000 + n}",
                "wt": str(wt),
                "branch": br,
            }
        return got

    def _undo_cut(self, wt: Path, br: str, made: dict) -> None:
        """A refused cut removes what it made itself (its worktree, its local branch, the branch it pushed),
        so the next pass does not stop at "exists already" and shows the real cause (ORCH-1000)."""
        for what, step in (
            ("pushed", lambda: self._git("push", "-q", "origin", "--delete", br)),
            ("wt", lambda: releaseworktree.remove(self, wt)),
            ("branch", lambda: self._git("branch", "-q", "-D", br)),
        ):
            if made.get(what):
                with contextlib.suppress(subprocess.TimeoutExpired, OSError, Refused):
                    step()

    def fix_range(self, fix: dict, cwd: str | Path) -> tuple[str, str]:
        """(base, head): the fix pull request's own change is `git diff base head`, nothing else (ORCH-786):
        from where its reviewed head meets develop as it was before the merge, to that head. The same for a
        merge commit (alone or a merge-queue group's) and a squash: never the merged commit's own content.
        Refused when the head is not known or was not what got merged."""
        sha, head = str(fix.get("sha") or ""), str(fix.get("head") or "")
        num = fix.get("number")
        if not (re.fullmatch(r"[0-9a-f]{40}", sha) and re.fullmatch(r"[0-9a-f]{40}", head)):
            raise Refused(f"the fix #{num} has no known merged commit and head")

        def git(*a: str, timeout: int = 120) -> subprocess.CompletedProcess:
            return self._run(["git", "-C", str(cwd), *a], timeout=timeout)

        parents = git("rev-list", "--parents", "-n", "1", sha).stdout.split()[1:]
        if not parents:
            raise Refused(f"the fix #{num}'s merged commit {sha[:8]} is not known here")
        if git("cat-file", "-e", f"{head}^{{commit}}").returncode != 0 and isinstance(num, int):
            git("fetch", "-q", "origin", f"refs/pull/{num}/head", timeout=180)  # a squashed branch is gone
        if git("cat-file", "-e", f"{head}^{{commit}}").returncode != 0:
            raise Refused(f"the fix #{num}'s reviewed head {head[:8]} is not known here")
        before = parents[0]
        if git("merge-base", "--is-ancestor", head, sha).returncode != 0 and len(parents) != 1:
            raise Refused(
                f"the fix #{num}'s own commits cannot be told apart in {sha[:8]} (its head is not in it)"
            )
        if git("merge-base", "--is-ancestor", head, before).returncode == 0:
            raise Refused(f"the fix #{num} was in develop before {sha[:8]}: nothing of its own")
        base = git("merge-base", head, before).stdout.strip()
        if not base:
            raise Refused(f"the fix #{num} shares no history with develop")
        return base, head

    def fix_files(self, fix: dict) -> list[str] | None:
        """Every path the fix's own change touches (a rename as both names), from git; None when unknown."""
        if self.sim is not None:
            got = fix.get("files")
            return None if got is None else [str(f.get("path") if isinstance(f, dict) else f) for f in got]
        try:
            base, top = self.fix_range(fix, self.cfg.clone)
        except Refused:
            return None
        r = self._run(
            ["git", "-C", str(self.cfg.clone), "diff", "-z", "--name-only", "--no-renames", base, top]
        )
        return [x for x in r.stdout.split("\0") if x] if r.returncode == 0 else None

    def cut_fix(self, n: int, k: int, fix: dict, body: str) -> dict | None:
        """Release n.k: a branch from main with ONLY the fix pull request's own change on top, pushed, and a
        pull request into main. Returns {number, url, wt, branch, sha}.

        Its own change is what the pull request itself shows: from where its last commit (head, the one that
        was reviewed) meets develop as it was before the merge, to that head. Never the merge commit as a
        whole: a merge-queue group merge commit holds the other pull requests of the group too (ORCH-786)."""
        br = f"release/part{n}.{k}-{now().astimezone().strftime('%m%d')}"
        wt = (self.cfg.worktrees or Path(".")) / f"release-{n}.{k}"

        def git(*a: str) -> subprocess.CompletedProcess:
            return self._run(["git", "-C", str(wt), *a])

        made: dict[str, bool] = {}  # what this cut made, so a refused cut removes only that (ORCH-1000)

        def go():
            self.bot_ok()
            if (
                not releaseworktree.drop_leftover(self, wt, releaseworktree.release_branch(f"{n}.{k}"))
                and wt.exists()
            ):
                raise Refused(f"{wt} exists already: look at it, remove it by its path")
            try:
                return attempt()
            except (Refused, subprocess.TimeoutExpired, OSError):
                self._undo_cut(wt, br, made)
                raise

        def attempt():
            self.secret_hit = None
            wt.parent.mkdir(parents=True, exist_ok=True)
            had_branch = self._git("rev-parse", "-q", "--verify", f"refs/heads/{br}").returncode == 0
            argv = ["-C", str(self.cfg.clone), "worktree", "add", "-q", str(wt), "-b", br, "origin/main"]
            r = releaseworktree.add(self, argv, wt, br, had_branch, made)
            if r.returncode != 0:
                raise Refused(f"git worktree: {(r.stderr or r.stdout).strip()[:200]}")
            base, tip = self.fix_range(fix, wt)
            patch = (wt.parent / f".release-{n}.{k}.patch").resolve()
            try:
                r = git("diff", "--binary", "--no-color", "--no-ext-diff", f"--output={patch}", base, tip)
                if r.returncode != 0 or not patch.is_file() or not patch.stat().st_size:
                    raise Refused(f"the fix #{fix['number']} has no change of its own")
                r = git("apply", "--3way", "--index", str(patch))
            finally:
                patch.unlink(missing_ok=True)
            if r.returncode != 0:
                git("reset", "-q", "--hard", "origin/main")
                raise Refused(
                    f"the fix #{fix['number']} does not apply on main as it is: "
                    f"{(r.stderr or r.stdout).strip()[:160]}"
                )
            msg = (
                f"Fix #{fix['number']}: {_short(fix.get('title') or 'fix', TITLE_MAX)}\n\n"
                f"Only the change of pull request #{fix['number']} ({base[:12]}..{tip[:12]}), "
                f"taken by the release keeper for fix release {n}.{k}."
            )
            r = git("commit", "-q", "--no-verify", "-m", msg)
            if r.returncode != 0:
                raise Refused(f"commit: {(r.stderr or r.stdout).strip()[:200]}")
            hits = secret_lines(body, self.root)
            if hits:
                self.secret_hit = hits[0]
                more = f" (and {len(hits) - 1} more)" if len(hits) > 1 else ""
                h0 = hits[0]
                raise Refused(
                    f"line {h0['line']} of the release text looks like it holds {h0['words']}{more}: "
                    f"{h0['shown']}"
                )
            top = git("rev-parse", "HEAD").stdout.strip()
            r = self._run(["git", "-C", str(wt), "push", "-q", "-u", "origin", br], timeout=300)
            if r.returncode != 0:
                raise Refused(f"push: {(r.stderr or r.stdout).strip()[:200]}")
            made["pushed"] = True
            r = self._run(
                [
                    self.gh,
                    "pr",
                    "create",
                    "--repo",
                    self.cfg.repo,
                    "--base",
                    "main",
                    "--head",
                    br,
                    "--title",
                    _short(f"Release {n}.{k}: {fix.get('title') or 'fix'}", TITLE_MAX),
                    "--body",
                    body,
                ]  # fmt: skip
            )
            if r.returncode != 0:
                raise Refused(f"pr create: {(r.stderr or r.stdout).strip()[:200]}")
            url = r.stdout.strip().splitlines()[-1]
            return {
                "number": int(url.rsplit("/", 1)[1]),
                "url": url,
                "wt": str(wt),
                "branch": br,
                "sha": top,
            }

        got = self.act(f"cut:release {n}.{k} with #{fix['number']}", go)
        if got is None and self.sim is not None:
            num = 9500 + int(fix["number"]) % 400
            got = {"number": num, "url": f"https://github.com/{self.cfg.repo}/pull/{num}", "wt": str(wt),
                   "branch": br, "sha": "f" * 40}  # fmt: skip
        return got

    def close_release(self, rel: dict) -> None:
        def go():
            self.bot_ok()
            self._run(
                [
                    self.gh,
                    "pr",
                    "close",
                    str(rel["pr"]),
                    "--repo",
                    self.cfg.repo,
                    "--delete-branch",
                    "--comment",
                    "Closed by the release keeper: develop moved past its red checks; the release is cut "
                    "again.",
                ]
            )
            if rel.get("wt") and Path(rel["wt"]).exists():
                self._git("worktree", "remove", "--force", rel["wt"])

        self.act(f"close:release {rel['n']} PR {rel['pr']}", go)

    def rerun_failed(self, run_id: str):
        """Run the failed jobs of one Actions run once more (a red release check gets one more try).
        Raises Refused when GitHub refused it."""

        def go():
            self.bot_ok()
            r = self._run([self.gh, "run", "rerun", str(run_id), "--failed", "--repo", self.cfg.repo])
            if r.returncode != 0:
                raise Refused(f"rerun {run_id}: {(r.stderr or r.stdout).strip()[:200]}")
            return True

        return self.act(f"rerun:{run_id}", go)

    def remove_wt(self, wt: str | None) -> None:
        if wt and (self.sim is not None or Path(wt).exists()):
            self.act(f"rmwt:{wt}", lambda: self._git("worktree", "remove", "--force", wt))

    # ---- a red after-merge run on develop (ORCH-1128)
    def rerun_once(self, run_id) -> bool:
        """rerun_failed, as yes/no: False when GitHub refused it (the refusal stays in the log)."""
        try:
            got = self.rerun_failed(run_id)
        except Refused:
            self.did[-1] += " failed"
            return False
        return got is not False

    def failed_tests(self, run_id) -> list[str]:
        """The test file names the failed jobs' log names on its failure lines (reads only)."""
        if self.sim is not None:
            return list(self.sim.get("failed_tests", {}).get(str(run_id), []))
        r = self._gh_read(["run", "view", str(run_id), "--repo", self.cfg.repo, "--log-failed"])
        return failed_test_files(r.stdout[-400_000:] if r.returncode == 0 else "")

    def merged_between(self, good: str, bad: str) -> list[dict] | None:
        """The pull requests that reached develop after `good` up to `bad`, each {pr, sha, files}: a merge
        queue group counts as its members (the queue's "take in #N" commits), any other merge as itself. sha
        is the commit whose first-parent diff is that pull request's change (git revert -m 1). None when git
        cannot tell (good is not before bad)."""
        if self.sim is not None:
            got = self.sim.get("merged_between")
            return None if got is None else list(got)
        if self._git("merge-base", "--is-ancestor", good, bad).returncode != 0:
            return None
        lg = self._git("log", "--first-parent", "--merges", "--format=%H%x1f%s", f"{good}..{bad}").stdout
        out: list[dict] = []
        for line in lg.splitlines():
            sha, _, subject = line.partition("\x1f")
            group = queue_merge(subject, self.cfg.repo)  # only the queue's own group merges
            members = [
                (m[1], x.split("\x1f", 1)[0])
                for x in self._git(
                    "log", "--first-parent", "--format=%H\x1f%s", f"{sha}^1..{sha}^2"
                ).stdout.splitlines()
                if group and (m := TAKE_IN.match(x.partition("\x1f")[2]))
            ]
            if not members and (m := MERGE_LINE.match(subject)):
                members = [(m[1], sha)]
            if not members:
                return None  # a merge the keeper cannot name: no guessing
            for pr, c in members:
                files = self._git("diff", "--name-only", f"{c}^1", c).stdout.split()
                out.append({"pr": int(pr), "sha": c, "files": files})
        return out

    def queue_entries(self) -> list[dict] | None:
        """The active queue's entries; None if unavailable."""
        if self.sim is not None:
            got = self.sim.get("queue")
            return None if got is None else list(got)
        if self.root is None:
            return None
        return mergequeue.Queue(self.root).snapshot["entries"]

    def revert(self, pr: int, sha: str, title: str, body: str, ticket: str) -> str | None:
        """A revert pull request into develop for one merged pull request, put first in the merge queue on the
        red-develop ticket (never a push to develop). The pull request's url, or None."""
        br = f"revert/pr-{pr}-{sha[:8]}"
        wt = (self.cfg.worktrees or Path(".")) / f"revert-{pr}"

        def go():
            queue = mergequeue.Queue(self.root)
            if not queue.provider:
                raise Refused("No merge queue is on. Check the workspace add-ons before opening a revert.")
            self.bot_ok()
            ours = rf"revert/pr-{pr}-[0-9a-f]{{8}}"
            if not releaseworktree.drop_leftover(self, wt, ours, only_half_made=True) and wt.exists():
                raise Refused(f"{wt} exists already: look at it, remove it by its path")
            if not self.secret_free(body):
                raise Refused("the revert text looks like it holds a secret: stop")
            wt.parent.mkdir(parents=True, exist_ok=True)
            had_branch = self._git("rev-parse", "-q", "--verify", f"refs/heads/{br}").returncode == 0
            made: dict[str, bool] = {}
            url = ""
            try:
                for argv in (
                    ["-C", str(self.cfg.clone), "worktree", "add", "-q", str(wt), "-b", br, "origin/develop"],
                    ["-C", str(wt), "revert", "--no-edit", "-m", "1", sha],
                    ["-C", str(wt), "push", "-q", "-u", "origin", br],
                ):
                    if argv[2] == "worktree":
                        r = releaseworktree.add(self, argv, wt, br, had_branch, made)
                    else:
                        r = self._run(["git", *argv], timeout=300)
                    if r.returncode != 0:
                        raise Refused(f"git {argv[2]}: {(r.stderr or r.stdout).strip()[:200]}")
                r = self._run(
                    [
                        self.gh,
                        "pr",
                        "create",
                        "--repo",
                        self.cfg.repo,
                        "--base",
                        "develop",
                        "--head",
                        br,
                        "--title",
                        title,
                        "--body",
                        body,
                    ]
                )
                if r.returncode != 0:
                    raise Refused(f"pr create: {(r.stderr or r.stdout).strip()[:200]}")
                url = r.stdout.strip().splitlines()[-1]
            finally:
                if wt.exists():
                    releaseworktree.remove(self, wt)
                if not url and made.get("branch"):  # the next try makes the same branch again
                    self._git("branch", "-q", "-D", br)
            q = self.orch(queue.add_args(url, ticket, first=True))
            if q.returncode != 0:
                self.note(
                    ticket,
                    f"Release keeper: the revert {url} could not join the merge queue: "
                    f"{(q.stderr or q.stdout).strip()[:300]}",
                )
            return url

        got = self.act(f"revert:#{pr}", go)
        if got is None and self.sim is not None:
            got = f"https://github.com/{self.cfg.repo}/pull/{8000 + pr}"
        return got


def secret_lines(text: str, root: Path | None) -> list[dict]:
    """Every line of `text` the secret check stops at: {line, kind, words, shown}. `shown` is the line with
    the value hidden, so a person can find the title it came from. Masked per line: a line that also holds a
    stored key, or a hider that cannot run, shows no text at all (fail closed)."""
    from orch import phone_results, phone_view, secretscan

    found = secretscan.find(text, root)
    stored = {f["line"] for f in found if f["kind"] == "stored-key"}
    hider = phone_results.value_hider(root) if root is not None else None
    rows = text.split("\n")

    def shown(n: int) -> str:
        if n in stored or not 0 < n <= len(rows) or (root is not None and hider is None):
            return "(not shown)"
        try:
            masked = phone_view.redact(rows[n - 1])
            masked = hider.hide_text(masked) if hider is not None else masked
        except Exception:  # noqa: BLE001 - never show a line that could not be masked
            return "(not shown)"
        return masked.strip()[:200]

    words = secretscan.WORDS
    return [{**f, "words": words.get(f["kind"], "a secret"), "shown": shown(f["line"])} for f in found]


# What a server program is built from besides its own folder and workflow (ORCH-5166): files it holds
# (include_str! in <part>/src) and the build's own steps. test_releasekeeper.py checks every held file
# is here.
BUILT_FROM = {
    "relay": ("contracts/", "workspace/src/orch_ui/static/"),
    "publish": ("contracts/", "workspace/src/orch_ui/static/tokens.css", "workspace/src/orch/templates/"),
}
BUILD_STEPS = (".github/workflows/ci.yml", ".github/actions/")


def built_from(part: str) -> list[str]:
    """Every path that decides what the program of `part` is: two commits equal in all of them give the
    same program."""
    return [*holds(part), f".github/workflows/{part}.yml", *BUILD_STEPS]


def holds(part: str) -> list[str]:
    """The paths whose files are in the program of `part`: its own folder and what it takes from others."""
    return [f"{part}/", *BUILT_FROM.get(part, ())]


def started_run(out: str, repo: str) -> int | None:
    """The id of the run `gh workflow run` says it made: the number in the run address it prints, of this
    repository only."""
    m = re.search(rf"(?<![\w.-]){re.escape(repo)}/actions/runs/(\d+)(?!\d)", out)
    return int(m[1]) if m else None


def own_run(run: dict, own) -> bool:
    """The run is one the keeper started itself: its id is among those GitHub named at the keeper's starts."""
    rid = run.get("databaseId")
    return isinstance(rid, int) and not isinstance(rid, bool) and rid in set(own or ())


def release_build_run(run: dict, sha: str, own=()) -> bool:
    """A run whose program may be a release's: a push to develop or main, or a run the keeper started
    itself (`own`: the ids of its starts) on the test branch of this very commit (release-test/<n>-<sha8>,
    pushed at `sha`). The branch's name is no proof: anyone who may push can make a branch of that name and
    start a run on it by hand (ORCH-5297)."""
    branch, event = str(run.get("headBranch") or ""), run.get("event")
    if event == "push":
        return branch in ("develop", "main")
    return (
        event == "workflow_dispatch"
        and own_run(run, own)
        and run.get("headSha") == sha
        and re.fullmatch(rf"{re.escape(TEST_BRANCH)}\d+-{re.escape(sha[:8])}", branch) is not None
    )


def names_commit(data: bytes, commit: str) -> bool:
    """The program holds the short name of `commit` (CI builds it in as ORCH_RELEASE; `--version` prints
    it)."""
    return len(commit) >= 8 and commit[:8].encode() in data


def is_linux_x86_64(head: bytes) -> bool:
    return (
        len(head) >= 20
        and head[:4] == b"\x7fELF"
        and head[4] == 2
        and int.from_bytes(head[18:20], "little") == 0x3E
    )


def needs_lines(part: str, names: list[str], diff: str) -> list[str]:
    out = []
    data = [x for x in names if re.search(r"migrat|schema|\.sql$", x, re.I)]
    svc = [x for x in names if x.startswith(f"{part}/deploy/")]
    plus = "\n".join(ln for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    minus = "\n".join(ln for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    new_env = sorted(
        set(re.findall(r"\bORCH_[A-Z0-9_]+", plus)) - set(re.findall(r"\bORCH_[A-Z0-9_]+", minus))
    )
    if new_env:
        out.append("new settings: " + ", ".join(new_env[:6]))
    if data:
        out.append("data changes: " + ", ".join(x.split("/")[-1] for x in data[:4]))
    if svc:
        out.append("service files: " + ", ".join(x.split("/")[-1] for x in svc[:4]))
    return out


# ---------------------------------------------------------------- words


def _short(text: str, n: int = TITLE_MAX) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def pr_number(u: dict) -> int | None:
    m = re.search(r"#(\d+)", u.get("subject") or "")
    return int(m[1]) if m else None


def pr_title(u: dict) -> str:
    """The pull request's own title; a bare merge subject only when the commit carried none."""
    if (u.get("title") or "").strip():
        return u["title"].strip()
    subj = u.get("subject") or ""
    return "" if re.match(r"Merge pull request #\d+", subj) else subj


def ticket_for_prs(rows: list[dict], repo: str) -> dict[int, dict]:
    """{pull request number: ticket} from the tickets' GitHub links (orch ref add <ticket> <PR url>)."""
    out: dict[int, dict] = {}
    for t in rows:
        for r in t.get("refs") or []:
            m = re.search(rf"github\.com/{re.escape(repo)}/pull/(\d+)", (r or {}).get("url") or "")
            if m and t.get("key"):
                out.setdefault(int(m[1]), t)
    return out


QUEUE_TITLE = re.compile(r"Merge queue: (#\d+(?:, #\d+)*)")  # the merge queue's group pull request


def queue_members(u: dict) -> list[int] | None:
    """The member pull requests of a merge queue group's merge commit (its title names them), else None."""
    m = QUEUE_TITLE.fullmatch((u.get("title") or "").strip())
    return [int(x) for x in re.findall(r"\d+", m[1])] if m else None


def work_items(unreleased: list[dict], titles: dict[int, str] | None = None) -> list[tuple[int | None, str]]:
    """(pull request number, title) per piece of work: a merge queue group stands for its member pull
    requests (#2112), never for itself; `titles` gives a member's own title. The keeper's own "merge main
    (ours)" commit is no work."""
    out: list[tuple[int | None, str]] = []
    for u in unreleased:
        num = pr_number(u)
        if num is None and RELEASE_MERGE.match(u.get("subject") or ""):
            continue
        members = queue_members(u)
        if members is not None:
            out += [(m, (titles or {}).get(m) or "") for m in members]
        else:
            out.append((num, pr_title(u)))
    return out


def queue_member_numbers(unreleased: list[dict]) -> list[int]:
    return [m for u in unreleased for m in queue_members(u) or []]


def highlights(
    unreleased: list[dict], rows: list[dict], repo: str, titles: dict[int, str] | None = None
) -> list[str]:
    """One line per piece of work that went to main: the ticket key and title when a ticket links the pull
    request (one line per ticket, however many pull requests it had), else the pull request's title and
    number. A merge queue group is listed as its member pull requests."""
    by_pr = ticket_for_prs(rows, repo)
    lines, seen = [], set()
    for num, title in work_items(unreleased, titles):
        t = by_pr.get(num) if num is not None else None
        if t is not None:
            if t["key"] in seen:
                continue
            seen.add(t["key"])
            lines.append(f"{t['key']} {_short(t.get('title') or title)}")
        else:
            title = _short(title) or "pull request"
            lines.append(f"{title} (#{num})" if num is not None else title)
    return lines


def release_body(
    n: int,
    sha: str,
    unreleased: list[dict],
    rows: list[dict],
    repo: str,
    signal: str,
    titles: dict[int, str] | None = None,
) -> str:
    lines = [
        f"Release {n}: develop {sha[:8]} -> main (tree equals develop; main merged with -s ours).",
        "",
        "What goes to main:",
    ]
    by_pr = ticket_for_prs(rows or [], repo)
    for num, title in work_items(unreleased, titles):
        t = by_pr.get(num) if num is not None else None
        title = _short(t.get("title") if t else title) or "pull request"
        tk = f"{t['key']} " if t else ""
        lines.append(f"- {tk}{title}" + (f" (#{num})" if num is not None else ""))
    lines += [
        "",
        f"Cut by the orch release keeper after green {signal} on this commit. Release merge, no new code.",
    ]
    return "\n".join(lines)


def _when(rec: dict) -> str:
    t = ts(rec.get("at"))
    return t.astimezone().strftime("%d %b %H:%M") if t else "earlier"


def highlight_block(items: list[str], budget: int) -> str:
    """The highlights, one per line, as many as fit the note (the rest counted)."""
    if not items:
        return " Highlights: see the release."
    text = " In it:"
    for i, it in enumerate(items):
        line = f"\n- {it}"
        rest = f"\n- and {len(items) - i} more (see the release)"
        if len(text) + len(line) + (len(rest) if i < len(items) - 1 else 0) > budget:
            return text + rest
        text += line
    return text


# ---------------------------------------------------------------- the pass


def replaced_jobs(jobs: list[dict]) -> set[str]:
    """The names of the phone jobs another develop push replaced while they waited (ORCH-6346, ci.yml):
    every one cancelled without a single step. Empty when one started, or the list does not say its steps.
    Which push is newer does not matter: an older one that asks for its turn late replaces a newer one."""
    phone = [j for j in jobs if str(j.get("name") or "").split(" / ")[0] == REPLACEABLE_JOB]
    if not all(j.get("conclusion") == "cancelled" and j.get("steps") == [] for j in phone):
        return set()
    return {str(j.get("name")) for j in phone}


def run_state(
    w: World,
    workflow: str,
    sha: str,
    since: datetime | None,
    events: tuple[str, ...],
    known: dict[str, str],
    branch: str = "develop",
    strict: bool = False,
    own=None,
) -> tuple[str, dict | None, list[str]]:
    """(green / red / cancelled / pending / none, the run, known-red jobs that failed) for the newest run on
    `sha` of the given events (created after `since`). Judged job by job: a known-red job and the roll-up job
    do not count, so the run's own conclusion (red through them) is not the signal. `strict`: a failed read of
    the jobs is Refused, never judged (see World.jobs). `own` (the ids of the runs the keeper started for this
    release): only those runs are looked at, so a run somebody else started on the same branch decides nothing
    (ORCH-5297). A develop push whose waiting phone suite another push replaced, with nothing else red, is
    "none": not red, and not green either, because the phone suite never ran on it (ORCH-6346). "cancelled":
    nothing failed, the run was only called off (cicancel.py, ORCH-6436)."""
    mine = [
        r
        for e in events
        for r in w.runs(workflow, e, branch)
        if r.get("headSha") == sha
        and r.get("event") in events
        and (own is None or own_run(r, own))
        and (since is None or (ts(r.get("createdAt")) or since) >= since)
    ]
    if not mine:
        return "none", None, []
    r = max(mine, key=lambda x: str(x.get("createdAt")))
    jobs = w.jobs(r.get("databaseId"), strict) if strict else w.jobs(r.get("databaseId"))
    if not jobs:  # no job list: the run as a whole
        if r.get("status") != "completed":
            return "pending", r, []
        return ("green" if r.get("conclusion") == "success" else "red"), r, []
    noted, state, bad = [], "green", []
    pushed = branch == "develop" and r.get("event") == "push"  # only a develop push shares the phone turn
    replaced = replaced_jobs(jobs) if pushed else set()
    for j in jobs:
        name = j.get("name") or ""
        if name in ROLLUP_JOBS or name in replaced:
            continue
        entry = known_name(name, known)
        if entry is not None:
            if job_done(j) and j.get("conclusion") not in ("success", "skipped"):
                noted.append(f"{name} ({known[entry]})")
            continue  # neither waited for nor a blocker
        if not job_done(j):
            state = "pending" if state == "green" else state
        elif j.get("conclusion") not in ("success", "skipped", "neutral"):
            state = "red"
            bad.append(j)
    if state == "red":
        off = cicancel.only_called_off(w, bad)
        if off is None or (off and not all(job_done(j) for j in jobs)):
            return "pending", r, noted  # not known yet, or the cancel is still ending the other jobs
        if off:
            state = "cancelled"
    if replaced and state == "green":
        state = "none"
    return state, r, noted


def red_jobs(w: World, r: dict | None, known: dict[str, str]) -> list[tuple[str, str, str]]:
    """(run id, job id, name) of every job that makes run `r` red (judged like run_state)."""
    if not r or not r.get("databaseId"):
        return []
    out = []
    for j in w.jobs(r.get("databaseId")) or []:
        name = j.get("name") or ""
        if name in ROLLUP_JOBS or known_name(name, known) is not None:
            continue
        if job_done(j) and j.get("conclusion") not in ("success", "skipped", "neutral"):
            out.append((str(r["databaseId"]), str(j.get("databaseId") or ""), name))
    return out


def second_try(rel: dict, names) -> None:
    """Remember the jobs this release ran once more: the Merge card and the release note name them."""
    rel["second_try"] = sorted(set(rel.get("second_try") or []) | set(names))


def second_try_words(rel: dict) -> str:
    names = rel.get("second_try") or []
    return f"Green only on the second try: {', '.join(names)}." if names else ""


def retry_time_limit(w: World, rel: dict, red: list[tuple[str, str, str]]) -> list[str] | None:
    """A release red ONLY through jobs that hit their time limit with every test passed: run those jobs again,
    once per run and release (ORCH-1050). None when the red is anything else or already had its retry."""
    if not red or any(not r or not j for r, j, _ in red):
        return None
    runs_ = sorted({r for r, _, _ in red})
    done = set(rel.get("retried") or [])
    if done & set(runs_):
        return None  # the second time it is a real red
    if not all(w.hit_time_limit(j) for _, j, _ in red):
        return None
    names = ", ".join(sorted({n for _, _, n in red}))
    if not all(w.run_done(r) for r in runs_):  # the logs come only once the whole run finished
        return [f"release {rel['n']}: {names} hit the time limit; waits for the rest of the run to judge it"]
    if not all(w.all_passed(j) for _, j, _ in red):
        return None
    for r in runs_:
        w.rerun(r)
    rel["retried"] = sorted(done | set(runs_))
    second_try(rel, {n for _, _, n in red})
    return [f"release {rel['n']}: {names} only hit the time limit with every test passed: started once more"]


def retry_red(w: World, rel: dict, red: list[tuple[str, str, str]]) -> list[str] | None:
    """A red test run of the release candidate: its failed jobs run once more, once per run and release,
    before the candidate is dropped (ORCH-6233), as a red release pull request (ORCH-1023) and a red develop
    push get one more try. None when there is nothing to try again: then the red counts."""
    if not red or any(not r or not j for r, j, _ in red):
        return None
    runs_ = sorted({r for r, _, _ in red})
    done = set(rel.get("retried") or [])
    if done & set(runs_):
        return None  # the second time it is a real red
    names = sorted({n for _, _, n in red})
    said = ", ".join(names)
    if not all(w.run_done(r) for r in runs_):  # GitHub runs failed jobs again only in a finished run
        since = ts(rel.get("dispatched_at"))
        if since and (now() - since).total_seconds() > TEST_TIMEOUT_H * 3600:
            return None
        return [f"release {rel['n']}: {said} red; runs once more when the whole run finished"]
    if not [r for r in runs_ if w.rerun_once(r)]:
        return None  # GitHub refused
    rel["retried"] = sorted(done | set(runs_))
    second_try(rel, names)
    return [f"release {rel['n']}: {said} red: ran the failed jobs once more"]


def _wf_name(f: str) -> str:
    return f.rsplit(".", 1)[0]


def open_red_ticket(rows: list[dict], words: str) -> dict | None:
    return next(
        (t for t in rows if (t.get("status") or "") not in DONE and words in (t.get("title") or "")), None
    )


FIX_DAYS = 2  # how long an exception the keeper records for a fix ticket lasts (owner 20 Nov, ORCH-178)


def fix_exceptions(w: World, rel: dict, bad: list[str]) -> list[str]:
    """Owner 20 Nov (ORCH-178, from ORCH-431): once the keeper's own "Release N checks are red" ticket links a
    fix pull request (orch ref add), the keeper records the named exception itself for each red check it put
    on that ticket: that ticket, ending FIX_DAYS later or when the ticket is done. The ticket and its checks
    come from the keeper's own record (rel["red_checks"], written when it opened or noted the ticket), never
    from a title or note anyone can edit. It shows on the Merge card and in the release note like one a person
    recorded; it is never renewed for the same ticket. Returns the lines when it recorded any (the release is
    judged again next pass)."""
    mine = rel.get("red_checks") or {}
    if not bad or not mine.get("ticket"):
        return []
    t = next(
        (
            x
            for x in w.tickets()
            if mine["ticket"] in (x.get("key"), x.get("id")) and (x.get("status") or "") not in DONE
        ),
        None,
    )
    if t is None:
        return []
    fix = next(
        (
            u
            for r in t.get("refs") or []
            if (
                m := re.search(
                    rf"github\.com/{re.escape(w.cfg.repo)}/pull/(\d+)", u := (r or {}).get("url") or ""
                )
            )
            and int(m[1]) != rel.get("pr")
        ),
        None,
    )
    if fix is None:
        return []
    key = str(t.get("key") or t["id"])
    have = w.exceptions()
    names = [
        c
        for c in bad
        if c in (mine.get("checks") or [])
        and not ((have.get(c) or {}).get("by") == BY and (have.get(c) or {}).get("ticket") == key)
    ]
    if not names:
        return []
    until = (now().date() + timedelta(days=FIX_DAYS)).isoformat()
    for c in names:
        w.record_exception(
            c,
            {"ticket": key, "until": until, "why": f"fix pull request {fix} linked to {key}"[:300], "by": BY,
             "at": now().isoformat(timespec="seconds")},
        )  # fmt: skip
    w.note(
        key, f"Release keeper: recorded a named exception until {until} for {', '.join(names)} (fix {fix})."
    )
    return [
        f"release {rel['n']}: {key} links the fix {fix}: recorded named exceptions until {until} for "
        f"{', '.join(names)}; judged again next pass"
    ]


def recut(w: World, st: dict, rel: dict, h: dict, what: str) -> bool:
    """A release held by red `what` (checks, walks) whose fix ticket is closed while develop moved on: close
    its pull request so the next pass cuts it again from the new develop. True when it did."""
    if (
        rel.get("fix")
        or h.get("green") == rel["sha"]
        or open_red_ticket(w.tickets(), f"Release {rel['n']} {what}")
    ):
        return False  # a fix release is never cut again from develop: its own fix makes it green
    w.close_release(rel)
    drop_walks(w, rel, "its pull request was closed and the release is cut again from the new develop", st)
    st["release"] = None
    st["skip_sha"] = None
    return True


def drop_walks(w: World, rel: dict, why: str, st: dict | None = None) -> list[str]:
    """A dropped release's walk tickets end with it (#2722): a walk of a commit that never ships is no work,
    and an open walk ticket was asked for more work hours later. The next cut starts its own walks.
    Except today's walk set (ORCH-3322): the next cut today gets no walks of its own and relies on it, so
    its walks go on with the commit they walk."""
    if st is not None:
        note_day_set(st, rel)  # walks started before the keeper kept the day's set
    wd = (st or {}).get("walk_day")
    if is_day_set(wd, rel) and wd.get("day") == today():
        wd["walks"] = rel.get("walks") or {}
        for s in wd["walks"].values():
            tid = (s or {}).get("ticket") if isinstance(s, dict) else None
            if tid and not str(tid).startswith("not opened"):
                w.note(
                    str(tid),
                    f"Release keeper: release {rel['n']} is dropped ({why}), but this walk goes on: it is "
                    f"today's walk set and the next release cut today relies on it. Walk commit "
                    f"{rel['sha'][:12]} and record the result as the note says.",
                )
        return [f"release {rel['n']}: its walks go on (today's walk set; the next cut today relies on them)"]
    out = []
    for name, s in (rel.get("walks") or {}).items():
        tid = (s or {}).get("ticket") if isinstance(s, dict) else None
        if not tid or str(tid).startswith("not opened"):
            continue
        line = f"Release {rel['n']} is dropped ({why}): this walk is not needed any more."

        def go(tid=tid, line=line):
            with contextlib.suppress(Refused, OSError, ValueError):
                ref = tickets.resolve(w.root, str(tid))
                if str(tickets.load(w.root, ref).get("status") or "") in DONE:
                    return
                tickets.log(w.root, ref, line[:NOTE_MAX], BY)
                tickets.set_status(w.root, ref, "dropped", BY)

        w.act(f"drop-walk:{name} {tid}", go)
        out.append(f"release {rel['n']}: the {name} walk ({tid}) ended with the release")
    return out


def today() -> str:
    """The day a walk set belongs to: this computer's own date (ORCH-3322)."""
    return now().astimezone().date().isoformat()


def is_day_set(wd, rel: dict) -> bool:
    """Whether the walk set `wd` (st["walk_day"] or a release's walks_from) is the one `rel` walked itself."""
    return isinstance(wd, dict) and str(wd.get("n")) == str(rel.get("n")) and wd.get("sha") == rel.get("sha")


def rely_on_day_set(w: World, rel: dict, st: dict) -> tuple[bool, list[str]]:
    """ORCH-3322, at most one walk set a day: a release cut on a day whose walk set another cut already
    started gets no walks of its own and relies on that set (rel["walks_from"]: {day, n, sha, walks}).
    It keeps relying while the day lasts, and later too once the set passed; a set that did not pass by
    the next day leaves it to walk itself (the new day's set). (True, lines) while it relies."""
    wd = st.get("walk_day") if isinstance(st.get("walk_day"), dict) else None
    src = rel.get("walks_from")
    out: list[str] = []
    if not isinstance(src, dict):
        if rel.get("walks") or not wd or wd.get("day") != today() or is_day_set(wd, rel):
            return False, []
        rel["walks_from"] = src = wd
        out.append(
            f"release {rel['n']}: no walks of its own; relies on today's walk set, the walks of release "
            f"{wd.get('n')} (commit {str(wd.get('sha') or '')[:12]})"
        )
    elif wd and is_day_set(wd, src):
        rel["walks_from"] = src = wd  # one object: what this pass writes on the set lands in both
    v = set_verdicts(w, src)
    if src.get("day") == today() or (v["passed"] and not v["failed"] and not v["waiting"]):
        return True, out + walk_calls(w, src)
    rel.pop("walks_from", None)
    return False, out + [
        f"release {rel['n']}: the walks of release {src.get('n')} did not pass on {src.get('day')}; "
        "this release walks itself today"
    ]


def start_walks(w: World, rel: dict, st: dict | None = None) -> list[str]:
    """One ticket per walk in github.release_walks that this release has not started yet. A fix release has
    none: it is one change on top of a release that was walked, and must ship within 30 minutes.
    At most one walk set a day (ORCH-3322): a later cut that day relies on the day's set (rely_on_day_set).
    Walk tickets are orch's own routine tickets: their helper starts on Sonnet and moves up when the work
    turns hard (ORCH-3320). With github.release_walk_call the walk runs as a script first and no helper
    starts with the ticket (ORCH-3321, walk_calls)."""
    if rel.get("fix"):
        return []
    st = st if st is not None else {}
    relies, out = rely_on_day_set(w, rel, st)
    if relies:
        return out
    started = rel.setdefault("walks", {})
    call = bool(w.cfg.walk_call)
    for name, skill in w.cfg.walks:
        if name in started:
            continue
        how = (
            f"Use the skill {skill}."
            if skill
            else f"Run this workspace's {name} walk as its skill or brief says."
        )
        first = (
            "The release keeper ran the walk script first and started you because it found something or "
            "could not run (see the last lines of this ticket and its files walk-steps.md, "
            "walk-findings.json, walk.log). Look at each finding; walk again where needed. "
            if call
            else ""
        )
        tid = w.new_ticket(
            w.cfg.role or "",
            f"Release {rel['n']}: {name} walk",
            f"Release {rel['n']} waits for this walk before its Merge card: pull request "
            f"{rel.get('url') or ''} "
            f"(commit {rel['sha'][:12]}). {first}{how} Walk exactly this commit in a test home or on a "
            "throwaway server, never on production or the real home. Open one ticket per bug you find. "
            f"Then record the result: orch github release-walk {rel['n']} {name} pass "
            '"<what was walked, one line>" '
            f'--commit {rel["sha"][:12]} (or fail "<the worst problem>"), and finish this ticket.',
            f"The {name} walk of release {rel['n']} is recorded as passed or failed",
            priority="normal",
            start=not call,
            small=True,
        )
        started[name] = {"ticket": tid, "at": now().isoformat()}
        if call:
            started[name]["call"] = "waiting"
        out.append(f"release {rel['n']}: opened the {name} walk ({tid})" if call else
                   f"release {rel['n']}: started the {name} walk ({tid})")  # fmt: skip
    note_day_set(st, rel)
    return out + walk_calls(w, rel)


def note_day_set(st: dict, rel: dict) -> None:
    """A release with walks of its own is the walk set of the day its first walk started (a set going on
    past midnight keeps its day); st["walk_day"] shares its walks dict, so script states land in both."""
    started = rel.get("walks")
    if rel.get("fix") or not started:
        return
    if is_day_set(st.get("walk_day"), rel):
        st["walk_day"]["walks"] = started
        return
    ats = [ts(s.get("at")) for s in started.values() if isinstance(s, dict)]
    first = min((a for a in ats if a), default=None)
    day = first.astimezone().date().isoformat() if first else today()
    st["walk_day"] = {"day": day, "n": rel["n"], "sha": rel["sha"], "walks": started}


def walk_calls(w: World, rel: dict) -> list[str]:
    """ORCH-3321: the walk scripts of this release, one at a time (one walk at a time on a machine). A script
    that ended without an answer (it died) hands its walk to the helper; the next waiting walk starts only
    when no script of this release is still running. Each walk's script starts once, never again."""
    started = rel.get("walks") or {}
    out: list[str] = []
    busy = False
    for name, s in started.items():
        if not isinstance(s, dict) or s.get("call") != "started":
            continue
        cs = w.walk_call_state(rel["n"], name)
        if cs.get("alive") and cs.get("sha") == rel["sha"]:
            busy = True
            continue
        if cs.get("sha") == rel["sha"] and cs.get("state") in ("pass", "helper", "dropped"):
            s["call"] = cs["state"]
            continue
        s["call"] = "helper"
        tk = str(s.get("ticket") or "")
        out.append(
            f"release {rel['n']}: the {name} walk script ended without an answer; {w.start_walk_helper(tk)}"
        )
    if busy:
        return out
    for name, s in started.items():
        if not isinstance(s, dict) or s.get("call") != "waiting":
            continue
        tk = str(s.get("ticket") or "")
        if not tk or tk.startswith("not opened"):
            s["call"] = "none"
            continue
        s["call"] = "started"
        out.append(f"release {rel['n']}: the {name} walk runs as a script ({tk}); "
                   f"{w.start_walk_call(tk, rel['n'], name, rel['sha'])}")  # fmt: skip
        break
    return out


WALK_TITLE = re.compile(r"^Release (\d+): ([a-z][a-z0-9-]{0,30}) walk$")


def walk_of(root: Path, ticket: dict) -> dict | None:
    """ORCH-1835: the release walk this ticket is, with the result its helper recorded:
    {"n", "name", "commit", "result": {verdict, line, commit, by, at} | None}; None for any other ticket.
    The keeper's open release names its walk tickets and the commit to walk (a result for another cut of the
    same number is no result, as in walk_verdicts); an earlier release's walk is known by the title
    start_walks gave it, its commit is no longer known ("")."""
    ids = {str(ticket.get("id") or ""), str(ticket.get("key") or "")} - {""}
    cfg = Cfg(root)
    found, sha = None, ""
    rel = _read_json(cfg.state_path).get("release")
    if isinstance(rel, dict) and isinstance(rel.get("walks"), dict):
        for name, s in rel["walks"].items():
            if isinstance(s, dict) and str(s.get("ticket") or "") in ids:
                found, sha = (str(rel.get("n") or ""), str(name)), str(rel.get("sha") or "").lower()
    if found is None:
        m = WALK_TITLE.match(" ".join(str(ticket.get("title") or "").split()))
        if m is None:
            return None
        found = (m.group(1), m.group(2))
        if isinstance(rel, dict) and str(rel.get("n") or "") == found[0]:
            sha = str(rel.get("sha") or "").lower()  # the open release of that number: its commit counts
            src = rel.get("walks_from")  # ORCH-3322: a cut again of that number relies on this walk
            if isinstance(src, dict) and str(src.get("n") or "") == found[0]:
                sha = str(src.get("sha") or "").lower()
    n, name = found
    got = _read_json(cfg.walks_path).get(n)
    r = got.get(name) if isinstance(got, dict) else None
    ok = isinstance(r, dict) and r.get("verdict") in ("pass", "fail")
    c = str(r.get("commit") or "") if ok else ""
    if ok and sha and not (len(c) >= 7 and sha.startswith(c)):
        ok = False
    return {"n": int(n) if n.isdigit() else n, "name": name, "commit": sha[:12], "result": r if ok else None}


def walk_verdicts(w: World, rel: dict) -> dict:
    """{"passed", "failed", "waiting"} lines for the walks of github.release_walks; only a result for this
    release's own commit counts (an earlier cut of the same number walked another one).
    A release that relies on the day's walk set (ORCH-3322) gets that set's lines and "relies" (which
    release and commit); a failed set holds it as waiting (it walks itself the next day), never red."""
    if rel.get("fix"):
        return {"passed": [], "failed": [], "waiting": []}
    src = rel.get("walks_from")
    if not isinstance(src, dict):
        return set_verdicts(w, rel)
    res = set_verdicts(w, src)
    res["relies"] = f"release {src.get('n')} (commit {str(src.get('sha') or '')[:12]})"
    if res["failed"]:
        res["waiting"] = [
            f"the walks of release {src.get('n')} that this release relies on failed "
            f"({'; '.join(res['failed'])}); it walks itself on the next day",
            *res["waiting"],
        ]
        res["failed"] = []
    elif res["waiting"]:
        res["waiting"] = [f"{x}, of release {src.get('n')}" for x in res["waiting"]]
    return res


def set_verdicts(w: World, rel: dict) -> dict:
    """walk_verdicts of one walk set: {n, sha, walks} of the release that walked."""
    res: dict[str, list[str]] = {"passed": [], "failed": [], "waiting": []}
    got = (w.walk_results() or {}).get(str(rel["n"])) or {}
    started = rel.get("walks") or {}
    status = {t.get(k): t.get("status") for t in w.tickets() for k in ("key", "id")}
    for name, _ in w.cfg.walks:
        s = started.get(name) or {}
        r = got.get(name) or {}
        tk = s.get("ticket") or "no ticket"
        c = str(r.get("commit") or "")
        fresh = bool(r) and len(c) >= 7 and rel["sha"].startswith(c)
        if fresh and r.get("verdict") == "pass":
            res["passed"].append(f"{name} ({tk})")
        elif fresh and r.get("verdict") == "fail":
            res["failed"].append(f"{name} ({tk}): {r.get('line') or 'failed'}")
        elif (status.get(tk) or "") in DONE:
            res["waiting"].append(
                f"{name} ({tk} finished without a result: "
                f"orch github release-walk {rel['n']} {name} pass|fail ... --commit {rel['sha'][:12]})"
            )
        else:
            res["waiting"].append(f"{name} ({tk})")
    return res


def proof_gaps(w: World, rel: dict, p: dict) -> list[str]:
    """What a release merged before its Merge card was missing: red checks with no recorded exception,
    unfinished checks, walks without a pass."""
    rollup = p.get("statusCheckRollup")
    ignore = frozenset(w.known_red()) | ROLLUP_JOBS
    gaps = []
    bad = failed_checks(rollup, ignore)
    if bad:
        gaps.append(f"red checks with no recorded exception: {', '.join(bad)}")
    elif checks_green(rollup, ignore) == "pending":
        gaps.append("its checks had not finished")
    wv = walk_verdicts(w, rel)
    if wv["failed"] or wv["waiting"]:
        gaps.append(f"walks without a pass: {'; '.join(wv['failed'] + wv['waiting'])}")
    return gaps


def red(
    w: World,
    st: dict,
    role: str,
    title: str,
    words: str,
    note: str,
    done_when: str,
    run_: dict | None = None,
) -> list[str]:
    """One top ticket per red thing: never a second while one about the same red run `run_` (whoever made it,
    ORCH-6343) or one with the same words is open."""
    same = w.ticket_of_run(run_, role) if run_ else None
    cur = same or open_red_ticket(w.tickets(), words)
    if cur:
        if same and run_ and run_.get("url"):
            w.link_run(cur, run_)
        st["red_ticket"] = str(cur.get("key") or cur["id"])
        if st.get("red_logged") != title:
            w.note(cur.get("key") or cur["id"], f"Release keeper: still red. {note[:600]}")
            st["red_logged"] = title
        return [f"red, ticket {cur.get('key') or cur['id']} is open"]
    tid = w.new_ticket(role, title, note, done_when, over_limit=True)  # a red base starts at once (ORCH-699)
    st["red_ticket"] = tid if tid and not str(tid).startswith("not opened") else None
    st["red_logged"] = title
    return [f"red: opened top ticket {tid} ({title})"]


def develop_red(w: World, st: dict, role: str) -> list[str]:
    """The after-merge runs on develop (every push, at night; the workflows of github.release_after_merge):
    macOS and Windows run only there, not in the merge queue (ORCH-315), with ORCH-1120 the heavy checks too.
    For the newest FINISHED push or nightly run of each workflow that is red (judged job by job, ORCH-1128):
      1. its failed jobs run once more (GitHub's attempt counter: a run already tried again is not);
      2. still red: the red-develop ticket opens (one per workflow; the same words as a red release run, so
         one ticket), and its pull request goes first in the merge queue (the add-on knows the keeper's
         red-run tickets);
      3. no pull request of that ticket in the queue github.release_revert_hours (2) after it opened: the one
         suspect pull request is undone by a revert pull request, first in the queue on that ticket."""
    known = w.known_red()
    out: list[str] = []
    mem = st.setdefault("after_merge", {})
    for wf in w.cfg.after_merge:
        rows = [r for e in ("push", "schedule") for r in w.runs(wf, e) if r.get("event") == e]
        rows.sort(key=lambda x: str(x.get("createdAt")), reverse=True)
        seen: set[str] = set()
        for r in rows:
            sha = r.get("headSha")
            if not sha or sha in seen:
                continue
            seen.add(sha)
            state, run_, _ = run_state(w, wf, sha, None, ("push", "schedule"), known)
            if state == "cancelled" and run_ and cihang.gave_up(st, run_.get("databaseId")):
                state = "red"  # the keeper's own cancel of a run that hung twice
            if state in ("red", "cancelled") and run_ and cihang.holds(st, run_.get("databaseId")):
                out.append(f"{_wf_name(wf)} on develop {sha[:8]}: cancelled for a hang; waits for its re-run")
                break
            if state in ("pending", "none", "cancelled"):
                continue
            if state == "green":
                mem.pop(wf, None)
            else:
                out += _red_after_merge(w, st, role, wf, sha, run_ or r, rows, known)
            break
    return out


def _red_after_merge(
    w: World, st: dict, role: str, wf: str, sha: str, run_: dict, rows: list[dict], known: dict
) -> list[str]:
    mem = st["after_merge"]
    rec = mem.get(wf) or {}
    name = _wf_name(wf)
    words = f"{name} run is red on develop"
    cur = open_red_ticket(w.tickets(), words)
    if rec.get("ticket") and (w.ticket(rec["ticket"]).get("status") or "") in DONE:
        # its ticket was closed while develop is still red: a fresh round
        rec = {k: rec[k] for k in ("first_red", "rid") if k in rec}
    rid = run_.get("databaseId")
    # 1. one more try, only for the first red run (a ticket already open: develop is known red, no reruns)
    if not cur and not rec.get("ticket") and rid is not None and int(run_.get("attempt") or 1) < 2:
        asked = ts(rec.get("rerun_at"))
        if rec.get("rerun") == rid and asked and (now() - asked).total_seconds() < TEST_TIMEOUT_H * 3600:
            return [f"{name} on develop {sha[:8]} is red; waits for its failed jobs to run once more"]
        if rec.get("rerun") != rid and w.rerun_once(rid):
            mem[wf] = {**rec, "rerun": rid, "rerun_at": now().isoformat(timespec="seconds")}
            return [f"{name} on develop {sha[:8]} is red: ran its failed jobs once more"]
    # 2. still red: the red-develop ticket (once per commit; the fix goes first in the merge queue)
    lines: list[str] = []
    if rec.get("red_sha") != sha:
        st["develop_red_sha"] = sha
        lines = red(
            w,
            st,
            role,
            f"{words} ({sha[:8]})",
            words,
            f"The {name} run on develop {sha[:8]} failed (and once more): {run_.get('url')}. It runs only on "
            "develop (after the merge), so fix it on develop with a normal pull request linked to this "
            "ticket: put it first in the merge queue. With no pull "
            f"request of this ticket in the queue {_hours(w.cfg.revert_hours)} after it opened, the release "
            "keeper opens a revert pull request for the pull request that broke it.",
            f"The next {name} run on develop is green",
            run_=run_,
        )
        if not (rec.get("ticket") or st.get("red_ticket")):
            return lines  # the ticket was not opened: no record, so the next pass tries again
        rec = {
            **rec,
            "red_sha": sha,
            "first_red": rec.get("first_red") or sha,
            "rid": rec.get("rid") or rid,
            "ticket": rec.get("ticket") or st.get("red_ticket"),
            "opened_at": rec.get("opened_at") or now().isoformat(timespec="seconds"),
        }
        rec.pop("rerun", None)
        rec.pop("rerun_at", None)
        mem[wf] = rec
    return lines + _revert_if_due(w, role, wf, rec, rows, known, str(run_.get("createdAt") or ""))


def last_green_before(w: World, wf: str, rows: list[dict], sha: str, known: dict) -> str | None:
    """The newest commit before `sha` whose run of wf finished green (from the runs listed, newest first)."""
    at = [str(r.get("createdAt")) for r in rows if r.get("headSha") == sha]
    if not at:
        return None
    for r in rows:
        c = r.get("headSha")
        if c and c != sha and str(r.get("createdAt")) < min(at):
            if run_state(w, wf, c, None, ("push", "schedule"), known)[0] == "green":
                return c
    return None


def _hours(h: float | None) -> str:
    return "never" if h is None else (f"{h:g} hours" if h != 1 else "1 hour")


def _revert_if_due(
    w: World, role: str, wf: str, rec: dict, rows: list[dict], known: dict, red_at: str
) -> list[str]:
    """3. The revert rule: the ticket open for revert_hours and none of its pull requests in the queue."""
    name = _wf_name(wf)
    key, opened = rec.get("ticket"), ts(rec.get("opened_at"))
    if w.cfg.revert_hours is None or not key or not opened or rec.get("revert"):
        return []
    if (now() - opened).total_seconds() < w.cfg.revert_hours * 3600:
        return []
    t = w.ticket(key)
    if (t.get("status") or "") in DONE:
        return []
    ids = {str(x) for x in (key, t.get("id"), t.get("key")) if x}
    queue = w.queue_entries()
    if queue is None:
        return [f"{name} red on develop: no merge queue here, so no revert pull request"]
    for e in queue:
        if str(e.get("ticket") or "") not in ids or e.get("state") == "out":
            continue
        # a fix waits or runs; a merged one counts until a red run started after its merge (it did not fix it)
        if e.get("state") != "merged" or (ts(e.get("ended")) or now()) > (ts(red_at) or now()):
            return []
    rec["revert"] = "looked"  # one look per red streak: never a second revert, never a retry loop
    good = last_green_before(w, wf, rows, rec["first_red"], known)
    members = w.merged_between(good, rec["first_red"]) if good else None
    if not members:
        why = "the last green commit is too far back" if not good else "git could not name the merges"
        w.note(
            key,
            f"Release keeper: no fix in the merge queue after {_hours(w.cfg.revert_hours)}, but no "
            f"revert: {why}. Fix it on develop.",
        )
        return [f"{name} red on develop: no revert ({why})"]
    tests = w.failed_tests(rec.get("rid") or "") if len(members) > 1 else []
    bad = suspect(members, tests)
    if bad is None:
        nums = ", ".join(f"#{m['pr']}" for m in members)
        w.note(
            key,
            f"Release keeper: no fix in the merge queue after {_hours(w.cfg.revert_hours)}; the merges "
            f"since the last green commit ({nums}) do not point at one pull request, so no revert. Fix it "
            "on develop or revert the right one by a pull request.",
        )
        return [f"{name} red on develop: no revert (not one clear suspect among {nums})"]
    pr = int(bad["pr"])
    body = (
        f"Reverts #{pr}: the {name} run on develop has been red since {rec['first_red'][:8]} and no fix "
        f"reached the merge queue within {_hours(w.cfg.revert_hours)} (release keeper, ticket {key}). "
        f"Failed tests: {', '.join(tests) or 'see the run'}. Bring the change back in a new pull request "
        "with the fix.\n\nOpened by the orch release keeper (no AI call)."
    )
    try:
        url = w.revert(pr, bad["sha"], f"Revert #{pr}: {name} red on develop", body, str(key))
    except Refused as e:
        w.note(key, f"Release keeper: the revert of #{pr} could not be opened: {e}")
        return [f"{name} red on develop: the revert of #{pr} failed ({e})"]
    rec["revert"] = url or "asked"
    w.note(
        key,
        f"Release keeper: no fix in the merge queue after {_hours(w.cfg.revert_hours)}: opened {url}, "
        f"which reverts #{pr}; it goes first in the merge queue.",
    )
    return [f"{name} red on develop: opened revert pull request {url} for #{pr}"]


WINVM_CONTEXT = ghmerge.WINDOWS_STATUS


def winvm_red(w: World, st: dict, role: str) -> list[str]:
    """The Windows checks on our own Windows VM (ORCH-1127) report as a commit status, not a workflow run:
    the newest develop commit with a FINISHED result that failed (after the dispatcher's one re-run) opens
    the same red-develop ticket as a red run, once per commit. A short set that passed is pending here too
    (yellow, ORCH-6645): neither red nor the green that ends a red."""
    for sha, state in w.winvm_results():
        if state == "pending":
            continue
        if state == "success" or st.get("winvm_red_sha") == sha:
            return []
        st["winvm_red_sha"] = sha
        return red(
            w,
            st,
            role,
            f"windows (winvm) is red on develop ({sha[:8]})",
            "windows (winvm) is red on develop",
            f"The Windows checks on our own Windows VM failed on develop {sha[:8]} (status "
            f"'{WINVM_CONTEXT}', after one re-run; logs on the Mac under ~/.orch-test/winvm-runs). Fix it on "
            "develop with a normal pull request and put it first in the merge queue.",
            "The next windows (winvm) result on develop is green (when only the short test set had failed: "
            "yellow, not fully checked, is enough)",
        )
    return []


def pass_once(w: World, st: dict, role: str, hold: str | None) -> list[str]:
    """One pass (see the module text). Test branches whose deletion failed are tried again first and kept in
    the state while they still fail (ORCH-1475)."""
    for br in st.pop("test_branches_left", None) or []:
        w.drop_test_branch(br)
    w.own_runs = [x for x in st.get("own_runs") or [] if isinstance(x, int) and not isinstance(x, bool)]
    try:
        return _pass(w, st, role, hold)
    finally:
        if w.own_runs:
            st["own_runs"] = w.own_runs[-OWN_RUNS_KEPT:]
        if w.left_branches:
            st["test_branches_left"] = sorted(set(w.left_branches))[-20:]


def _pass(w: World, st: dict, role: str, hold: str | None) -> list[str]:
    out: list[str] = []
    h = w.heads()
    try:  # before the red checks: a run it cancelled for a hang is not a red to act on (ORCH-3395)
        out += cihang.tend(w, st, role)
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        out.append(f"the hung-job check could not run: {e}")
    try:
        out += develop_red(w, st, role)
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        out.append(f"the develop check could not run: {e}")
    try:
        out += winvm_red(w, st, role)
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        out.append(f"the Windows VM check could not run: {e}")
    try:
        out += quarantine_red(w, st, role)
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        out.append(f"the quarantine check could not run: {e}")
    try:
        out += flaws_red(w, st, role)
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        out.append(f"the known-flaws check could not run: {e}")
    try:  # every pass, so a review starts while a pull request is still open
        sec_lines, sec_holds = secreview.tend(w, st, role)
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        sec_lines, sec_holds = [f"security check could not run: {e}"], ["the security check could not run"]
    out += sec_lines
    rel = st.get("release")
    foreign = w.open_release()
    if foreign and not (rel and rel.get("pr") == foreign.get("number")):
        return out + [f"release PR {foreign['number']} is open and was not cut by the keeper: watching only"]

    if not rel or rel.get("phase") == "testing":  # a fix for the newest release goes before anything else
        lane = fix_lane(w, st, hold, sec_holds)
        if st.get("release") is not rel:
            return out + lane
        out += lane
        rel = st.get("release")

    if rel and rel.get("phase") in ("gate", "card"):
        p = w.pr(rel["pr"])
        if p.get("state") == "MERGED":
            if rel["phase"] == "gate":  # merged before the keeper put its Merge card: what proof was missing
                rel["unproven"] = proof_gaps(w, rel, p)
            rel["phase"] = "merged"
        elif p.get("state") == "CLOSED":
            out.append(f"release {rel['n']} PR {rel['pr']} was closed by someone: back to idle")
            w.remove_wt(rel.get("wt"))
            out += drop_walks(w, rel, "its pull request was closed", st)
            st["release"] = None
            return out
        elif rel["phase"] == "gate":
            out += start_walks(w, rel, st)
            req = w.required("main")  # the branch the release goes INTO; never develop's
            if req is None:
                return out + [f"release {rel['n']}: could not read the rules of main; asked again next pass"]
            waiting = not_reported(p.get("statusCheckRollup"), req or REQUIRED_FALLBACK)
            if waiting:
                return out + [
                    f"release {rel['n']}: release checks still running "
                    f"(not reported yet: {', '.join(waiting)})"
                ]
            ignore = frozenset(w.known_red()) | ROLLUP_JOBS
            g = checks_green(p.get("statusCheckRollup"), ignore)
            if g != "green":  # no card is owed now: a refusal from before is no longer the news
                rel.pop("card_error", None)
                rel.pop("card_at", None)
            if g == "pending":
                return out + [f"release {rel['n']}: release checks still running"]
            if g == "red":
                bad = ", ".join(failed_checks(p.get("statusCheckRollup"), ignore)) or "see the pull request"
                runs = failed_runs(p.get("statusCheckRollup"), ignore)
                again = rel.get("reran") or {}
                if runs and not again:  # one more try: a flaky test must not close it (ORCH-1023)
                    # written before the call: the new try starts after this time at GitHub
                    rel["reran"] = {"runs": runs, "at": now().isoformat()}
                    asked = []
                    for run_id in runs:
                        try:
                            w.rerun_failed(run_id)
                            asked.append(run_id)
                        except Refused as e:  # refused: no endless retries, the red path below goes on
                            out.append(f"release {rel['n']}: could not run {run_id} again: {e}")
                    if asked:
                        return out + [
                            f"release {rel['n']}: checks red on {bad}; ran the failed jobs once more"
                        ]
                elif again:
                    since = ts(again.get("at"))
                    if (
                        since
                        and now() - since < timedelta(hours=TEST_TIMEOUT_H)
                        and failed_before(p.get("statusCheckRollup"), since, ignore)
                    ):
                        return out + [f"release {rel['n']}: waits for the failed jobs to finish once more"]
                if recut(w, st, rel, h, "checks"):
                    return out + [
                        f"release {rel['n']}: checks were red, develop moved and the fix ticket is closed: "
                        "closed the pull request; cut again next pass"
                    ]
                names = failed_checks(p.get("statusCheckRollup"), ignore)
                if fixed := fix_exceptions(w, rel, names):
                    return out + fixed
                lines = red(
                    w,
                    st,
                    role,
                    f"Release {rel['n']} checks are red: {bad}"[:120],
                    f"Release {rel['n']} checks",
                    f"The release pull request {p.get('url')} into main is red on: {bad}. Fix it on "
                    "develop (a normal pull request); the release keeper closes this release and cuts it "
                    "again once develop "
                    "has the fix and this ticket is done. A red check ships only with a named exception: "
                    "link the fix pull request to this ticket (orch ref add) and the release keeper records "
                    f"one for the checks named here until {FIX_DAYS} days later, so the release goes without "
                    'a new cut; or a person records one: orch github release-exception "<check>" --ticket '
                    "<key> --until <YYYY-MM-DD>.",
                    f"Release {rel['n']}'s checks are green (after a fix on develop)",
                )
                mine = rel.get("red_checks") or {}  # which checks the keeper put on which ticket (ORCH-178)
                if st.get("red_ticket") and mine.get("ticket") != st["red_ticket"]:
                    mine = {"ticket": st["red_ticket"], "checks": []}
                if mine:
                    mine["checks"] = sorted(set(mine.get("checks") or []) | set(names))
                    rel["red_checks"] = mine
                return out + lines
            wv = walk_verdicts(w, rel)
            if wv["failed"]:
                bad = "; ".join(wv["failed"])
                if recut(w, st, rel, h, "walks"):
                    return out + [
                        f"release {rel['n']}: a walk failed, develop moved and the fix ticket is closed: "
                        "closed the pull request; cut again next pass"
                    ]
                return out + red(
                    w,
                    st,
                    role,
                    f"Release {rel['n']} walks failed: {bad}"[:120],
                    f"Release {rel['n']} walks",
                    f"A walk of release {rel['n']} ({p.get('url')}) failed: {bad}. Fix what it found on "
                    "develop (one ticket per bug); the release keeper closes this release and cuts it again "
                    "once develop has the fixes and this ticket is done.",
                    f"Every walk of release {rel['n']} passes (after the fixes on develop)",
                )
            if wv["waiting"]:
                return out + [
                    f"release {rel['n']}: checks green; waits for the walks: {'; '.join(wv['waiting'])}"
                ]
            allowed = w.known_red()
            excused = [
                f"{c} ({allowed[e]})"
                for c in failed_checks(p.get("statusCheckRollup"), ROLLUP_JOBS)
                if (e := known_name(c, allowed)) is not None
            ]
            rel["known_red"] = sorted(set((rel.get("known_red") or []) + excused))
            walked = (
                f" No walks of its own: it relies on today's walk set, release {wv['relies']}, whose walks "
                f"passed: {', '.join(wv['passed'])}."
                if wv.get("relies")
                else f" Walks passed: {', '.join(wv['passed'])}."
            )
            second = second_try_words(rel)
            proof = (
                (f" Red by a named exception: {', '.join(excused)}." if excused else "")
                + (f" {second}" if second else "")
                + (walked if wv["passed"] else "")
            )
            ask = [
                role,
                *card_question(f"Merge release {rel['n']} into main?", [proof.strip()] if proof else []),
                "--link",
                f"Release {rel['n']}",
                "--open",
                p["url"],
                "--merge",
                "--release",
                "--then",
                f"Release {rel['n']} goes to main; then this workspace updates to it and you get the "
                "highlights.",
            ]
            r = None if w.dry or (w.sim is not None and "ask" not in w.sim) else w.ask(ask)
            w.did.append(f"card:release {rel['n']}")
            w.asked.append(ask)
            if r is not None and r.returncode != 0:
                return out + card_refused(w, rel, role, refusal(r))
            rel.pop("card_error", None)
            rel.pop("card_at", None)
            rel["phase"] = "card"
            out.append(f"release {rel['n']}: checks green, Merge card on the role ticket")
        if rel["phase"] == "card":
            r = w.act("tend-releases", lambda: tend_releases(w))
            p = w.pr(rel["pr"]) if r is not None or w.sim is not None else p
            if p.get("state") == "MERGED":
                rel["phase"] = "merged"
            else:
                return out + [
                    f"release {rel['n']}: waits for the Merge (the owner's click, or by itself when "
                    "Settings allow it)"
                ]

    if rel and rel.get("phase") == "merged":
        return out + installed(w, st, role, rel, h)

    dep = st.get("deploy")
    if dep:
        out += deploy_answered(w, st, role, dep)

    if rel and rel.get("phase") == "testing":
        since = ts(rel.get("dispatched_at"))
        if rel.get("to_start") and not (since and now() - since > timedelta(hours=TEST_TIMEOUT_H)):
            out += releasestart.start(w, st, rel)
            if releasestart.missing_tests(w, rel):
                return out
        known = w.known_red()
        states, noted = [], []
        tbr = rel.get("test_branch") or "develop"  # develop: a release dispatched before ORCH-1475
        for wf, _ in w.cfg.workflows:
            try:
                s_, r_, n_ = run_state(
                    w,
                    wf,
                    rel["sha"],
                    since,
                    ("workflow_dispatch",),
                    known,
                    tbr,
                    strict=True,
                    own=releasestart.own_ids(w, wf, rel),
                )
            except (Refused, subprocess.TimeoutExpired) as e:
                # GitHub did not answer: say that, never "pending"; the test branch stays (ORCH-3381)
                why = e if isinstance(e, Refused) else f"GitHub did not answer in {int(e.timeout or 0)} s"
                return out + [
                    f"release {rel['n']}: could not read the {_wf_name(wf)} test run on {rel['sha'][:8]}: "
                    f"{why}; again next pass"
                ]
            if s_ == "cancelled" and r_ and cihang.gave_up(st, r_.get("databaseId")):
                s_ = "red"
            if s_ in ("red", "cancelled") and r_ and cihang.holds(st, r_.get("databaseId")):
                s_ = "pending"  # cancelled for a hang, about to run again (ORCH-3395)
            states.append((_wf_name(wf), s_, r_))
            noted += n_
        rel["known_red"] = noted
        per_run = [red_jobs(w, r_, known) for _, s_, r_ in states if s_ == "red"]
        # a red run without a job list (red as a whole) is never retried, nor are the others with it
        reds = [x for jobs_ in per_run for x in jobs_] if per_run and all(per_run) else []
        again = (retry_time_limit(w, rel, reds) or retry_red(w, rel, reds)) if reds else None
        if again:
            return out + again
        for name, s_, r_ in states:
            if s_ == "red":
                st["release"] = None
                st["skip_sha"] = rel["sha"]
                st.pop("cancelled_sha", None)
                w.drop_test_branch(rel.get("test_branch"))
                return out + red(
                    w,
                    st,
                    role,
                    f"{name} run is red on develop (release {rel['n']} blocked)",
                    f"{name} run is red on develop",
                    f"The full {name} run on develop {rel['sha'][:8]} failed: {(r_ or {}).get('url')}. "
                    f"Release {rel['n']} waits until develop has the fix; the release keeper tests the new "
                    "head by "
                    "itself.",
                    f"The next {name} run on develop is green",
                    run_=r_,
                )
        if off := [n_ for n_, s_, _ in states if s_ == "cancelled"]:
            return out + cicancel.drop_release(w, st, role, rel, off)
        if all(s_ == "green" for _, s_, _ in states):
            rel["phase"] = "cut"
            w.drop_test_branch(rel.pop("test_branch", None))
        else:
            if since and (now() - since).total_seconds() > TEST_TIMEOUT_H * 3600:
                st["release"] = None
                w.drop_test_branch(rel.get("test_branch"))
                return out + [
                    f"release {rel['n']}: test runs did not finish in {TEST_TIMEOUT_H} h; again next pass"
                ]
            return out + [
                f"release {rel['n']}: "
                + ", ".join(f"{n_} {s_}" for n_, s_, _ in states)
                + f" on {rel['sha'][:8]}"
            ]

    if rel and rel.get("phase") == "cut":
        return out + cut_now(w, st, h, role)

    if rel:
        return out
    # idle
    un = h["unreleased"]
    if not h.get("green"):
        return out + ["no develop commit is fully green yet: nothing is cut"]
    if not un:
        return out + ["green develop has nothing main does not have"]
    if hold:
        return out + [f"on hold: {hold}"]
    if sec_holds:
        return out + ["waits for every security OK: " + ", ".join(sec_holds)]
    nums = {int(m[1]) for u in un if (m := re.search(r"#(\d+)", u["subject"]))}
    nums |= set(queue_member_numbers(un))  # a queue group's merge names the group; the label is on a member
    urgent = sorted(nums & w.urgent())
    last = w.last_release_at()  # only a merged release moves the pace; a blocked or red try does not
    gap_h = (now() - last).total_seconds() / 3600 if last else 999
    if not urgent and gap_h < MIN_GAP_H:
        return out + [
            f"{len(un)} unreleased pull request(s); last release {gap_h:.1f} h ago, next after "
            f"{MIN_GAP_H} h (or at once for an {URGENT_LABEL} one)"
        ]
    sha = h["green"]  # never develop's head: only a commit whose own push run finished green (ORCH-314)
    if st.get("skip_sha") == sha:
        why = "was cancelled twice" if st.get("cancelled_sha") == sha else "was red"
        return out + [f"develop {sha[:8]} {why}; waiting for develop to move"]
    n = w.last_release() + 1
    rel = {"n": n, "sha": sha, "unreleased": un, "phase": "testing", "dispatched_at": now().isoformat()}
    if urgent:
        out.append(f"urgent pull request(s) {', '.join('#' + str(x) for x in urgent)}: release now")
    known = w.known_red()
    nightly = [run_state(w, wf, sha, None, ("schedule",), known) for wf, _ in w.cfg.workflows]
    if all(s_ == "green" for s_, _, _ in nightly):
        rel["known_red"] = [x for _, _, n_ in nightly for x in n_]
        rel["phase"] = "cut"
        st["release"] = rel
        out.append(f"release {n}: the nightly runs on {sha[:8]} are green")
        return out + cut_now(w, st, h, role)
    try:
        rel["test_branch"] = w.test_branch(n, sha)
    except (Refused, subprocess.TimeoutExpired, OSError) as e:
        return out + [f"release {n}: could not make the test branch for {sha[:8]}: {e}; again next pass"]
    st["release"] = rel
    rel["to_start"] = [wf for wf, _ in w.cfg.workflows] + [PROGRAMS]
    return out + releasestart.start(w, st, rel)


def _other_change(hold: str, fix: dict) -> bool:
    """A security hold that names another pull request or another commit than the fix: the fix release ships
    only the fix pull request's own change (cut_fix), so those cannot hold it. A hold on a merge-queue group
    names the group, and the group's other pull requests are not shipped. Any other hold (the check could not
    run, a commit of the fix itself or its merge commit ...) counts."""
    m = re.match(r"^#(\d+) \(", hold) or re.match(r"^([0-9a-f]{7,40}) \(", hold)
    if not m:
        return False
    v = m[1]
    if hold.startswith("#"):
        return v != str(fix["number"])
    return not any(str(fix.get(k) or "").startswith(v) for k in ("sha", "head"))


def _own_review_hold(w: World, st: dict, fix: dict) -> tuple[str | None, list[str]]:
    """(hold, lines) for the fix pull request's own security review, for the head it was merged with. A fix
    merged inside a merge-queue group has no hold of its own in the release's list (that names the group), so
    it is checked here, over exactly the files the fix release ships: when one is a watched path, only an OK
    for that head lets it ship. A missing review is started here (ORCH-786)."""
    n, head = str(fix["number"]), str(fix.get("head") or "")
    files = w.fix_files(fix)
    if files is None:
        return f"#{n} (its own changed files are not known)", []
    hits = secreview.matched(files, secreview.patterns(w.cfg.security_paths))
    if not hits:
        return None, []
    sec = st.get("security") if isinstance(st.get("security"), dict) else {}
    sec.setdefault("prs", {})
    st["security"] = sec
    e = sec["prs"].get(n)
    lines: list[str] = []
    if not isinstance(e, dict) or (e.get("sha") != head and not secreview._open(w, e.get("tid"))):
        pr = {"number": int(n), "title": fix.get("title"), "url": fix.get("url"), "headRefOid": head}
        lines.append(secreview._start(w, sec, w.cfg.role or "", pr, hits, secreview._window(w)))
        e = sec["prs"].get(n)
    if not isinstance(e, dict) or not head or e.get("sha") != head:
        return f"#{n} (no security review of its merged head yet)", lines
    got = secreview._effective(e, (w.security_verdicts() or {}).get(n))
    if got in secreview.OK:
        return None, lines
    return f"#{n} (security review " + ("found problems)" if got == "problems" else "has no OK yet)"), lines


def fix_lane(w: World, st: dict, hold: str | None, sec_holds: list[str] | None = None) -> list[str]:
    """A merged pull request labelled "fix for release N", N the newest release on main, not shipped yet: cut
    release N.k from main with only that change, at once (no pace, no other work, no walks). Its checks, Merge
    card and update then go the normal way. A release that was being tested waits; it is tested after."""
    try:
        fixes = w.fixes()
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        return [f"the fix lane could not read merged fixes: {e}"]
    done = set(st.get("fixes_shipped") or [])
    try:
        newest = w.last_release()
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError, TypeError) as e:
        return [f"the fix lane could not read the newest release: {e}"]
    todo = [f for f in fixes if f["number"] not in done and f["release"] == newest]
    stale = [f for f in fixes if f["number"] not in done and f["release"] != newest]
    out = [
        f"#{f['number']} is labelled a fix for release {f['release']}, but the newest release is {newest}: "
        "it ships with the next release"
        for f in stale
    ]
    st["fixes_shipped"] = sorted(done | {f["number"] for f in stale})[-100:]
    if not todo:
        return out
    if hold:
        return out + [f"fix #{todo[0]['number']} for release {newest} waits: on hold: {hold}"]
    fix = sorted(todo, key=lambda f: f["number"])[0]
    mine = [x for x in sec_holds or [] if not _other_change(x, fix)]  # fail closed: unknown holds count
    own, started = _own_review_hold(w, st, fix)
    out += started
    if own and own not in mine:
        mine.append(own)
    if mine:  # the same rule as every release: no cut before the security OK of what it ships
        return out + [
            f"fix #{fix['number']} for release {newest} waits for its security OK: " + ", ".join(mine)
        ]
    k = w.fix_count(newest) + 1
    label = f"{newest}.{k}"
    rel = st.get("release")
    if rel:  # a normal release was being tested: it starts again after the fix release
        out.append(f"release {rel['n']}: testing stopped for fix release {label}; tested again after it")
        w.drop_test_branch(rel.get("test_branch"))
        st["release"] = None
    body = (
        f"Fix release {label}: release {newest} plus only #{fix['number']} "
        f"({_short(fix.get('title') or '')}).\n\n"
        f"Cut by the release keeper from main: the change of {fix.get('url') or '#' + str(fix['number'])} "
        "and nothing else. No walks: it is one change on top of a walked release."
    )
    try:
        got = w.cut_fix(newest, k, fix, body)
    except Refused as e:
        st["fixes_shipped"] = sorted(set(st["fixes_shipped"]) | {fix["number"]})[-100:]
        return out + red(
            w,
            st,
            w.cfg.role or "",
            f"Fix release {label} could not be cut: #{fix['number']}"[:120],
            f"Fix release {label}",
            f"The fix {fix.get('url')} for release {newest} could not be shipped as {label}: {e}. Ship it "
            "with the next release, or make a pull request that applies on main and label it again.",
            f"Fix release {label} is out, or the fix ships with the next release",
        )
    if not got:
        if w.dry:  # ORCH-5447: a dry run cuts nothing, so an empty answer is no failure
            return out + [f"fix release {label}: would be cut from main with only #{fix['number']}"]
        return out + [f"fix release {label}: cut failed (see the log); tried again next pass"]
    st["fixes_shipped"] = sorted(set(st["fixes_shipped"]) | {fix["number"]})[-100:]
    st["release"] = {
        "n": label,
        "fix": fix["number"],
        "sha": got.get("sha") or "",
        "unreleased": [],
        "phase": "gate",
        "pr": got["number"],
        "url": got["url"],
        "wt": got["wt"],
        "main_before": w.heads()["main"] if w.sim is None else (w.sim.get("heads") or {}).get("main"),
    }
    return out + [
        f"fix release {label}: cut with only #{fix['number']}, pull request {got['url']}; its checks next"
    ]


def tend_releases(w: World) -> dict:
    """`orch review tend-releases` in this process: merges the release when the owner allowed it."""
    from orch import review

    try:
        return review.tend_releases(w.root, known_red=w.known_red())
    except Refused as e:  # inside a helper, or GitHub said no: the owner's click still works
        return {"refused": str(e)}


def member_titles(w: World, unreleased: list[dict], rows: list[dict]) -> dict[int, str]:
    """The own titles of queue group members no ticket names (one GitHub read, only when there are any)."""
    need = set(queue_member_numbers(unreleased)) - set(ticket_for_prs(rows, w.cfg.repo))
    return w.pr_titles(need) if need else {}


def cut_now(w: World, st: dict, h: dict, role: str | None = None) -> list[str]:
    rel = st["release"]
    signal = " and ".join(_wf_name(wf) for wf, _ in w.cfg.workflows)
    un, rows = rel.get("unreleased") or [], w.tickets()
    body = release_body(rel["n"], rel["sha"], un, rows, w.cfg.repo, signal, member_titles(w, un, rows))
    w.secret_hit = None
    try:
        got = w.cut(rel["n"], rel["sha"], body)
    except Refused as e:
        out = [f"release {rel['n']}: cut failed: {e}"]
        hit = w.secret_hit
        if hit and role and rel.get("secret_card") != hit["shown"]:
            out.append(secret_card(w, rel, role, hit))
        elif not hit and role:
            out += _cut_failed_again(w, st, rel, role, str(e))
        return out
    if not got:
        if w.dry:
            return [f"release {rel['n']}: would be cut from {rel['sha'][:8]}"]
        return [f"release {rel['n']}: cut failed (see the log)"]
    rel.pop("cut_failed", None)
    rel.update(phase="gate", pr=got["number"], url=got["url"], wt=got["wt"], main_before=h["main"])
    return [f"release {rel['n']}: cut, pull request {got['url']}; its checks next", *start_walks(w, rel, st)]


def _cut_failed_again(w: World, st: dict, rel: dict, role: str, why: str) -> list[str]:
    """The same cut failure on a second pass in a row opens one top ticket, so it is not only in the run log
    (#1998: a leftover folder stopped every cut for 9 hours and nobody was told)."""
    last = rel.get("cut_failed") or {}
    times = int(last.get("times") or 0) + 1 if last.get("why") == why else 1
    rel["cut_failed"] = {"why": why[:300], "times": times}
    if times < 2:
        return []
    return red(
        w,
        st,
        role,
        f"Release {rel['n']} is not cut: {why}"[:120],
        f"Release {rel['n']} is not cut",
        f"The release keeper tried to cut release {rel['n']} on {times} passes in a row and stopped each "
        f"time at: {why} Fix what it names; the keeper tries again every pass and cuts it by itself.",
        f"Release {rel['n']} is cut",
    )


def secret_card(w: World, rel: dict, role: str, hit: dict) -> str:
    """One card per release and line: which line of the release text the secret check stopped at (masked).
    The keeper tries again every pass; the card only says what to change."""
    q = (
        f"Release {rel['n']} is not cut: line {hit['line']} of its release text looks like it holds "
        f"{hit['words']}. Did you change the title it comes from?"
    )
    options = ["I changed the title", "Leave it for now"]
    facts = [
        f'Line {hit["line"]}: "{hit["shown"]}"',
        "The line comes from a ticket title, or for a pull request without a ticket from its merge commit: "
        "change the ticket's title (or link that pull request to a ticket with a plain title).",
        "The next pass cuts the release by itself.",
    ]
    args = [role, *card_question(q, facts, options), "--option", options[0], "--option", options[1]]
    r = w.ask([*args, "--recommend", "I changed the title"]) if not (w.dry or w.sim is not None) else None
    w.did.append(f"card:release {rel['n']} secret line {hit['line']}")
    if r is not None and r.returncode != 0:
        return f"release {rel['n']}: the card was refused: {(r.stderr or r.stdout).strip()[:200]}"
    rel["secret_card"] = hit["shown"]
    return f"release {rel['n']}: card on the role ticket names line {hit['line']} of the release text"


def card_refused(w: World, rel: dict, role: str, why: str) -> list[str]:
    """ORCH-5447: orch ask refused the Merge card of a green release. Kept in the state (orch needs shows it,
    needs.merge_rows) and written on the role ticket once per reason; the next pass tries again."""
    n, why = rel["n"], why or "no reason given"
    url = rel.get("url") or w.pr(rel["pr"]).get("url")
    if url:
        rel["url"] = url
    if rel.get("card_error") != why:
        w.note(
            role,
            f"Release {n} is green, but its Merge card was not saved: {why} The release keeper tries again "
            "every pass" + (f"; or merge it yourself: {url}" if url else "."),
        )
    rel["card_error"] = why
    rel.setdefault("card_at", now().isoformat())
    return [f"release {n}: the Merge card was refused: {why}"]


def installed(w: World, st: dict, role: str, rel: dict, h: dict) -> list[str]:
    """Merged: update here, prepare the deploy, note the highlights, remove the worktree."""
    n = rel["n"]
    u = w.act("update", lambda: w.orch(["update", "--json"]))
    upd = (
        "updated"
        if (u is None or getattr(u, "returncode", 0) == 0)
        else "update refused: " + ((u.stderr or u.stdout).strip()[:200])
    )
    servers = w.cfg.servers
    base = rel.get("main_before") or h["main"]
    # ORCH-5182: also a file the program holds from outside its folder; not a change of the build alone
    changed = sorted(x for x in set(servers) if w.changed(base, rel["sha"], holds(x)))
    running = {x: w.running(x, rel["sha"]) for x in changed}
    for x, rec in running.items():
        if rec and rec.get("by") == "health page":
            w.record_deployed([x], rec["sha"], "release keeper (the server's health page)")
    parts = [x for x in changed if not running[x]]
    prep = {x: prepare(w, x, n, rel["sha"], base) for x in parts}
    for x in [x for x in parts if prep[x].get("live")]:  # production already runs this very program
        w.record_deployed([x], rel["sha"], "release keeper (same program on the server)")
        running[x] = {"at": now().isoformat()}
    parts = [x for x in changed if not running[x]]
    done = [x for x in changed if running[x]]
    host = None
    if parts:
        dep = {
            "n": n,
            "what": " and ".join(parts),
            "sha": rel["sha"],
            "prep": {x: prep[x] for x in parts},
            "at": now().isoformat(),  # since when it waits: orch needs turns it red after a day (ORCH-4076)
        }
        if w.cfg.deploy_by:
            dep["by"] = w.cfg.deploy_by  # the card names it; a yes goes there
        st["deploy"] = dep
        host = w.host_problem(parts)
        if host:
            dep["host"] = host  # no card while the host is wrong: deploy_answered checks again every pass
        else:
            deploy_card(w, role, dep)
    un = rel.get("unreleased") or []
    if un:
        rows = w.tickets()
        items = highlights(un, rows, w.cfg.repo, member_titles(w, un, rows))
    else:  # a release from before the keeper kept its list: the lines of its pull request
        items = [ln[2:] for ln in (w.pr(rel["pr"]).get("body") or "").splitlines() if ln.startswith("- ")]
    comp = companion_offer(w, role, n, rel["sha"])
    kr = rel.get("known_red") or []
    gaps = rel.get("unproven") or []
    second = second_try_words(rel)
    head = f"Release {n} is on main and installed here ({upd})." + (
        f" It reached main without its proof: {'; '.join(gaps)}." if gaps else ""
    )
    tail = (
        (f"\nRed by a named exception: {', '.join(kr)}." if kr else "")
        + (f"\n{second}" if second else "")
        + "".join(
            f"\nThe {x} server already runs this release"
            + (f" (deployed {_when(running[x])})" if running[x].get("at") else "")
            + ": nothing to deploy."
            for x in done
        )
        + (
            f"\nThe {' and '.join(parts)} server changed: "
            + (
                "the deploy question could not be saved; the keeper will retry."
                if st.get("deploy", {}).get("ask_error")
                else "a deploy card waits."
            )
            if parts and not host
            else ""
        )
        + (
            f"\nThe {' and '.join(parts)} server changed, but {host}; the deploy card comes once it answers."
            if host
            else ""
        )
        + (f"\n{comp}" if comp else "")
    )
    w.note(role, head + highlight_block(items, NOTE_MAX - len(head) - len(tail)) + tail)
    w.remove_wt(rel.get("wt"))
    st["release"] = None
    st["last_installed"] = n
    return [
        f"release {n}: merged, {upd}, highlights noted"
        + (f", WITHOUT PROOF ({'; '.join(gaps)})" if gaps else "")
        + (
            (
                ", deploy question not saved"
                if st.get("deploy", {}).get("ask_error")
                else ", deploy card asked"
            )
            if parts and not host
            else ""
        )
        + (f", no deploy card: {host}" if host else "")
        + (f", {' and '.join(done)} already deployed" if done else "")
        + (f", {comp[0].lower()}{comp[1:]}" if comp else "")
    ]


def companion_version(tag: str) -> tuple[int, int, int]:
    m = COMPANION_TAG.match(tag)
    return (int(m[1]), int(m[2]), int(m[3])) if m else (-1, -1, -1)


def companion_offer(w: World, role: str, n: int, sha: str) -> str | None:
    """After release `n` reached main: one "Companion X.Y.Z release" ticket when companion/ changed since the
    newest companion-v tag, X.Y.Z that tag with the last number one up. While a Companion release ticket is
    still open, the new changes go on it as a note instead of a second ticket. The keeper never signs or
    publishes the Companion: that stays the owner's release.sh run. Returns a line for the note, or None."""
    tag = w.companion_tag()
    if not tag:
        return None
    if not [f for f in w.changed(tag, sha, [COMPANION_DIR]) if f.startswith(COMPANION_DIR)]:
        return None
    merged = w.merged_between(tag, sha)
    if merged is not None:
        nums = sorted({m["pr"] for m in merged if any(f.startswith(COMPANION_DIR) for f in m["files"])})
        titles = w.pr_titles(set(nums))
        items = [f"#{x} {titles.get(x, '')}".rstrip() for x in nums]
    else:
        items = []
    if not items:  # a tag off develop's history, or no pull request named: the commit subjects
        items = w.companion_log(tag, sha)
    listing = "\n".join(f"- {x}" for x in items[:40]) or f"- (see git log {tag}..{sha[:12]} -- companion/)"
    if len(items) > 40:
        listing += f"\n- and {len(items) - 40} more"
    a, b, c = companion_version(tag)
    v = f"{a}.{b}.{c + 1}"
    title = f"Companion {v} release"
    cur = next(
        (
            t
            for t in w.tickets()
            if COMPANION_TITLE.match(str(t.get("title") or "")) and t.get("status") not in DONE
        ),
        None,
    )
    if cur:
        key = str(cur.get("key") or cur["id"])
        w.note(key, f"Release {n} brought Companion changes since {tag}:\n{listing}")
        return f"Companion changes since {tag}: added to the open {key}."
    note = (
        f"Release {n} brought orch Companion changes since {tag}, so the Companion needs its own "
        f"release:\n"
        f"{listing}\n\n"
        f"Steps (companion/mac/README.md, Release): the owner runs companion/mac/release.sh with "
        f"COMPANION_VERSION={v} (signing and notarizing: the owner's step, never in CI or by a helper); then "
        f"gh release create companion-v{v} --latest=false with orch-Companion-{v}.dmg and .zip, and last "
        f"companion-latest.json to the companion-latest release (--clobber). A bigger change may take a "
        f"bigger number; the ticket title then changes with it."
    )
    tid = w.new_ticket(
        role,
        title,
        note,
        f"companion-v{v} is on GitHub with its .dmg and .zip, and companion-latest.json names it",
        priority="normal",
        start=False,
    )
    if w.dry:
        return f"Companion changes since {tag}: would open {title}."
    if not tid or str(tid).startswith("not opened"):
        return f"Companion changes since {tag}: the release ticket was {tid or 'not opened'}."
    return f"Companion changes since {tag}: ticket {tid} ({title})."


def _asked_id(r) -> str | None:
    """The question id `orch ask --json` printed, or None (also None when the command failed)."""
    if getattr(r, "returncode", 0) != 0:
        return None
    try:
        qid = json.loads(getattr(r, "stdout", "") or "{}").get("id")
    except (ValueError, AttributeError):
        return None
    return qid if isinstance(qid, str) and qid else None


def fact_lines(lines: list[str], most: int = FACTS_MAX) -> list[str]:
    """`lines` as --fact lines of `orch ask`: each cut between words into pieces of at most FACT_MAX
    characters, at most `most` in all (the last one ends in "..." when words were left out)."""
    out: list[str] = []
    for line in lines:
        rest = " ".join(str(line or "").split())
        while rest:
            if len(out) == most:
                out[-1] = out[-1][: FACT_MAX - 3].rstrip() + "..."
                return out
            cut = rest if len(rest) <= FACT_MAX else rest[: FACT_MAX + 1].rsplit(" ", 1)[0][:FACT_MAX]
            out.append(cut)
            rest = rest[len(cut) :].strip()
    return out


def card_question(q: str, facts: list[str], options: list[str] | None = None) -> list[str]:
    """[q, --fact ...] for `orch ask`, checked here as `orch ask` checks it, so a keeper card is never one
    orch itself refuses (ORCH-2571, ORCH-4076)."""
    from orch import cardkinds

    cardkinds.refuse_bad_question(q, options or [], options is None)
    args = [q]
    for f in fact_lines(facts):
        args += ["--fact", f]
    return args


def deploy_card_args(role: str, dep: dict, facts: bool = True) -> list[str]:
    """The `orch ask` words of the deploy card: one short question, each server's prepared line a fact."""
    n, what, prep = dep["n"], dep["what"], dep.get("prep") or {}
    by = dep.get("by")
    yes = f"Ask {by} now" if by else "Deploy now"
    options = [yes, "Already deployed", "Later"]
    lines = [prep_line(x, prep.get(x) or {}) for x in what.split(" and ")] if facts else []
    q = f"Release {n} {DEPLOY_ASK} {what} server. "
    q += f"Shall I ask the {by} workspace to install it?" if by else "Deploy it to production now?"
    args = [role, *card_question(q, lines, options)]
    for o in options:
        args += ["--option", o]
    return [*args, "--recommend", yes, "--json"]


def refusal(r) -> str:
    """What a failed `orch ask` said, one line (empty when it said nothing)."""
    text = (getattr(r, "stderr", "") or "").strip() or (getattr(r, "stdout", "") or "").strip()
    line = " ".join(text.splitlines()[0].split()) if text else ""
    line = line.removeprefix("Refused:").strip()
    return line if len(line) <= ASK_ERROR_MAX else line[: ASK_ERROR_MAX - 3].rstrip() + "..."


def ask_wait(attempts: int) -> timedelta:
    """The wait before the next try of a card not saved after `attempts` tries."""
    return timedelta(minutes=ASK_WAITS_MIN[min(max(attempts, 1), len(ASK_WAITS_MIN)) - 1])


def deploy_card(w: World, role: str, dep: dict) -> None:
    """The Deploy now / Already deployed / Later card for the prepared servers of a release. When `orch ask`
    refuses it, the same card without the facts is tried at once (a fact orch refuses never hides the card);
    when that fails too, the refusal is kept in ask_error and the next try waits (ask_next, ASK_WAITS_MIN)."""
    dep["ask_attempts"] = int(dep.get("ask_attempts") or 0) + 1
    dep["ask_at"] = now().isoformat()
    what = dep["what"]
    r = w.act(f"deploy-card:{what}", lambda: w.ask(deploy_card_args(role, dep)))
    qid = _asked_id(r)
    if not qid and r is not None and not w.dry and w.sim is None:
        first = refusal(r)
        r = w.ask(deploy_card_args(role, dep, facts=False))
        qid = _asked_id(r)
        why = first if qid else (refusal(r) or first)
    else:
        why = refusal(r) if r is not None else ""
    if qid:
        dep["qid"] = qid
        for k in ("ask_error", "ask_next"):
            dep.pop(k, None)
    elif not w.dry and w.sim is None:
        dep["ask_error"] = "The deploy question was not saved" + (f": {why}" if why else ".")
        dep["ask_next"] = (now() + ask_wait(dep["ask_attempts"])).isoformat()
        w.did[-1] += " failed"
    else:
        dep["ask_next"] = (now() + ask_wait(dep["ask_attempts"])).isoformat()


def deploy_answered(w: World, st: dict, role: str, dep: dict) -> list[str]:
    # since when it waits (orch needs): a deploy from before ORCH-4076 kept no time
    dep.setdefault("at", dep.get("ask_at") or now().isoformat())
    parts = dep["what"].split(" and ")
    if dep.get("asked"):  # the other workspace was asked: wait until the servers answer with the release
        if not all(w.running(x, dep.get("sha") or "") for x in parts):
            return [f"deploy: asked {dep['by']}; {dep['what']} does not run release {dep['n']} yet"]
        st["deploy"] = None
        w.record_deployed(parts, dep["sha"], f"{dep['by']} (the server's health page)")
        w.note(role, f"Release {dep['n']}: the {dep['what']} server runs it now.")
        return [f"deploy: {dep['what']} runs release {dep['n']} now"]
    if dep.get("host") and w.cfg.deploy_by:  # waited for a server key: another workspace installs now
        dep.pop("host")
        if dep.get("sha") and all(w.running(x, dep["sha"]) for x in parts):
            st["deploy"] = None
            w.record_deployed(parts, dep["sha"], "release keeper (the server's health page)")
            w.note(role, f"Release {dep['n']}: the {dep['what']} server already runs it; nothing to install.")
            return [f"deploy: {dep['what']} already runs release {dep['n']}"]
        dep["by"] = w.cfg.deploy_by
        deploy_card(w, role, dep)
        return [f"deploy: {dep.get('ask_error') or 'deploy card asked'}"]
    if dep.get("host"):  # #2060: the card waits until the deploy host answers and runs the service
        host = w.host_problem(parts)
        if host:
            dep["host"] = host
            return [f"deploy: release {dep['n']} has no deploy card yet: {host}"]
        dep.pop("host")
        for x in parts:
            if isinstance((dep.get("prep") or {}).get(x), dict):
                dep["prep"][x]["prod"] = w.prod_sha(x)
        deploy_card(w, role, dep)
        return [f"deploy: the deploy host answers now; {dep.get('ask_error') or 'deploy card asked'}"]
    ticket = w.ticket(role)
    if not dep.get("qid"):
        # Recover a successful ask whose output was lost before trying again. Old releases kept no id.
        prefix = f"Release {dep['n']} {DEPLOY_ASK} {dep['what']} server."
        question = next(
            (q for q in ticket.get("questions", []) if str(q.get("text", "")).startswith(prefix)), None
        )
        if question and question.get("id"):
            dep["qid"] = question["id"]
            for k in ("ask_error", "ask_next"):
                dep.pop(k, None)
        elif not question:
            parts = dep["what"].split(" and ")
            if dep.get("sha") and all(w.running(x, dep["sha"]) for x in parts):
                st["deploy"] = None  # deployed by hand while the card could not be saved: nothing to ask
                return [f"deploy: {dep['what']} already runs release {dep['n']}; no deploy card needed"]
            due = ts(dep.get("ask_next"))
            if due and now() < due:  # ORCH-4076: tried again after a growing wait, never given up
                return [
                    f"deploy: release {dep['n']} card not saved ({dep.get('ask_error') or 'no answer'}); "
                    f"next try {due.strftime('%H:%M')} UTC"
                ]
            deploy_card(w, role, dep)
            return [
                "deploy: deploy card asked"
                if dep.get("qid")
                else f"deploy: {dep.get('ask_error') or 'the question was not saved'}; it will be retried"
            ]
    ans = deploy_answer(ticket, dep["n"], dep.get("qid"), w.root if w.sim is None else None)
    by = dep.get("by")
    yes = f"Ask {by} now" if by else "Deploy now"
    if ans == yes and dep.get("sha") and all(w.running(x, dep["sha"]) for x in parts):
        st["deploy"] = None  # deployed by hand between the card and the answer: no second production deploy
        w.note(role, f"Release {dep['n']}: the {dep['what']} server already runs it; no deploy ticket.")
        return [f"deploy: {dep['what']} already runs release {dep['n']}"]
    if ans == "Already deployed":
        if dep.get("sha"):
            w.record_deployed(parts, dep["sha"], "owner (Already deployed)")
        st["deploy"] = None
        return [f"deploy: the owner said {dep['what']} is already deployed"]
    if by and ans == yes:
        return hand_over(w, st, role, dep)
    if ans == "Deploy now":
        tid = w.new_ticket(
            role,
            f"Deploy release {dep['n']} {dep['what']} to production",
            f"The owner said Deploy now. Deploy the {dep['what']} server of release {dep['n']} to "
            "production with the usual procedure (CI artifact, backup, health checks). No tests on "
            "production. When the health "
            f"checks answer, write down what runs there: orch github release-deployed "
            f"{dep['what'].replace(' and ', ',')}={dep.get('sha') or '<release commit>'}"
            + helper_steps(dep.get("prep") or {}, w.cfg.deploy_script),
            "The production health checks answer with the new version",
            priority="high",
        )
        st["deploy"] = None
        return [f"deploy go: ticket {tid}"]
    if ans:
        st["deploy"] = None
        return [f"deploy: the owner said {ans}"]
    return []


def hand_over(w: World, st: dict, role: str, dep: dict) -> list[str]:
    """The owner's yes: one text to the workspace that installs. Not sent: kept and tried again after growing
    waits. Sent: with health pages the deploy waits until the servers answer with the release (orch needs
    turns it red after a day); without them the note on the role ticket is the end of it."""
    by, what, n = dep["by"], dep["what"], dep["n"]
    due = ts(dep.get("send_next"))
    if due and now() < due:
        return [f"deploy: release {n} not sent to {by} ({dep.get('send_error')}); next try {due:%H:%M} UTC"]
    text, summary = releasehandover.message(dep, role, w.cfg.repo, w.cfg.health)
    args = ["relay", "send", by, text, "--summary", summary, "--ticket", role, "--by", BY]

    def send():
        try:
            return w.orch(args)
        except (subprocess.TimeoutExpired, OSError) as e:
            return SimpleNamespace(returncode=1, stdout="", stderr=str(e))

    r = w.act(f"send:{by} release {n}", send)
    if w.dry:
        return [f"deploy: would ask {by} to install release {n}"]
    if r is not None and r.returncode != 0:
        dep["send_attempts"] = int(dep.get("send_attempts") or 0) + 1
        dep["send_error"] = refusal(r) or "no answer"
        dep["send_next"] = (now() + ask_wait(dep["send_attempts"])).isoformat()
        w.did[-1] += " failed"
        return [f"deploy: release {n} not sent to {by} ({dep['send_error']}); it will be retried"]
    for k in ("send_error", "send_next"):
        dep.pop(k, None)
    w.note(role, f"Release {n}: asked {by} to install the {what} server.")
    if all(x in w.cfg.health for x in what.split(" and ")):
        dep["asked"] = now().isoformat()
    else:
        st["deploy"] = None
    return [f"deploy: asked {by} to install release {n}"]


def prepare(w: World, part: str, n: int, sha: str, base: str) -> dict:
    """Deploy preparation of one server, no production change: {"ready", "run", "path", "sha256", "prod",
    "live", "needs", "why"}. A step that cannot be done says why; the deploy helper then does it by hand."""
    out: dict = {"ready": False}
    rec = w.deployed().get(part)
    known = rec["sha"] if isinstance(rec, dict) and rec.get("sha") else base
    if w.cfg.deploy_by:
        out["ssh"] = False  # the card says nothing about a server key
        out["unread"] = part in w.cfg.health and not w.live_commit(part)
    try:
        out["needs"] = w.needs_person(w.live_commit(part) or known, sha, part)
    except (Refused, OSError, subprocess.TimeoutExpired) as e:
        out["needs"] = [f"could not compare: {str(e)[:80]}"]
    try:
        run = w.built_run(part, sha)
        if not run:
            out["why"] = f"no green {part} build of this tree yet"
            return out
        out["run"] = run.get("databaseId")
        dest = w.cfg.stage_dir / f"{part}-r{n}"
        of = str(run.get("headSha") or "")
        got = w.act(f"fetch:{part} run {out['run']}", lambda: w.fetch_built(part, out["run"], dest, of))
        if got is None and w.sim is not None:
            got = w.fetch_built(part, out["run"], dest, of)
        if got is None:  # dry run
            out["why"] = "dry run: not fetched"
            return out
        if not got.get("linux"):
            out["why"] = "the built program is not for Linux x86_64"
            return out
        if not got.get("commit"):
            out["why"] = "the built program does not name the commit of its run"
            return out
        out.update(path=got.get("path"), sha256=got.get("sha256"), commit=of, ready=True)
        w.drop_old_stages(part)
    except (Refused, OSError, subprocess.TimeoutExpired, ValueError) as e:
        out["why"] = f"fetch failed: {str(e)[:120]}"
        return out
    out["prod"] = w.prod_sha(part)
    out["live"] = bool(out["prod"] and out["prod"] == out.get("sha256"))
    return out


def prep_line(part: str, p: dict) -> str:
    """One plain sentence for the deploy card."""
    if not p.get("ready"):
        return f"The {part} server is not prepared ({p.get('why') or 'unknown'}); it is fetched at install."
    needs = "; ".join(p.get("needs") or []) or "no new settings or data changes"
    line = f"The {part} server is fetched and checked ({needs})."
    if p.get("unread"):
        line += f" What the {part} server runs now could not be read from its health page."
    if p.get("ssh", True) and not p.get(
        "prod"
    ):  # after the 19 Nov server move the deploy host pointed at the stopped server, unnoticed
        line += (
            f" Production's {part} program could not be read over ssh: check that the deploy host and key "
            "settings (github.release_deploy_host, github.release_deploy_key) point at the server that runs "
            "it now."
        )
    return line


def helper_steps(prep: dict, script: str | None = None) -> str:
    """The prepared facts for the deploy helper, so the go costs a short run."""
    lines = []
    for part, p in prep.items():
        if p.get("ready"):
            how = f"install with {script} {part} {p['path']}" if script else "install it"
            lines.append(
                f"\n{part}: prepared program {p['path']} (sha256 {p['sha256']}, CI run {p.get('run')}); "
                f"production runs sha256 {p.get('prod') or 'unknown'}. Back up the program and the "
                f"database first, then {how}."
            )
        else:
            lines.append(
                f"\n{part}: not prepared ({p.get('why') or 'unknown'}): fetch the CI artifact yourself, "
                "only from a ci run of a push to develop or main."
            )
        if p.get("needs"):
            lines.append(f" Look at: {'; '.join(p['needs'])}.")
    return "".join(lines)


def deploy_answer(ticket: dict, n: int, qid: str | None = None, root: Path | None = None) -> str | None:
    """A person's answer to the deploy card: the very question the keeper asked (its id; the words only for a
    card asked before ids were kept), answered by a human:. Anything else is no answer: "Deploy now" leads to
    production, so an agent's answer never counts, and with `root` the ticket is read through
    history.acted_ticket, where an answer this computer cannot prove (a synced one, one a limited helper
    wrote) is not a human: one."""
    if root is not None:
        from orch import history

        ticket = history.acted_ticket(root, ticket)
    for q in ticket.get("questions") or []:
        if qid is not None and q.get("id") != qid:
            continue
        if qid is None and f"Release {n} {DEPLOY_ASK}" not in (q.get("text") or ""):
            continue
        if not q.get("answer") or not str(q.get("answered_by") or "").startswith("human:"):
            continue
        return q["answer"]
    return None


# ---------------------------------------------------------------- state and entry points


def read_state(cfg: Cfg) -> dict:
    try:
        p = cfg.state_path
        if p.stat().st_size > STATE_MAX:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(cfg: Cfg, st: dict) -> None:
    """ORCH-6068: over STATE_ROOM the oldest security reviews go, never the release itself."""

    def text(prs: dict | None = None) -> str:
        out = st if prs is None else {**st, "security": {**st["security"], "prs": prs}}
        return json.dumps(out, indent=1, default=str) + "\n"

    sec = st.get("security")
    if len(text()) > STATE_ROOM and isinstance(sec, dict) and isinstance(sec.get("prs"), dict):
        rows = {k: v for k, v in sec["prs"].items() if isinstance(v, dict)}
        sec["prs"] = secreview.let_go(rows, sec.get("live"), text, STATE_ROOM)
    cfg.run_dir.mkdir(parents=True, exist_ok=True)
    runs._atomic(cfg.state_path, text())


def hold_text(cfg: Cfg) -> str | None:
    try:
        return cfg.hold_path.read_text(encoding="utf-8").strip() or "hold set"
    except OSError:
        return None


def lifts_hold(why: str) -> bool:
    """The words that lift a hold instead of setting one (a person's step in the CLI, ORCH-5171)."""
    return " ".join((why or "").split()).lower() in ("off", "none", "")


def set_hold(root: Path, why: str) -> str | None:
    """`orch github release-hold "<why>"` stops cutting; off lifts it. Returns the hold text or None."""
    cfg = Cfg(root)
    v = " ".join((why or "").split())[:300]
    if lifts_hold(v):
        with contextlib.suppress(FileNotFoundError):
            cfg.hold_path.unlink()
        return None
    cfg.run_dir.mkdir(parents=True, exist_ok=True)
    runs._atomic(cfg.hold_path, v + "\n")
    return v


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def set_exception(
    root: Path, check: str, ticket: str | None, until: str | None, why: str | None, by: str
) -> dict | None:
    """`orch github release-exception "<check>" --ticket <key> --until <YYYY-MM-DD> [--why ...]`: a named
    exception that lets this one check be red in a release until the date or until the ticket is done.
    `off` as the ticket removes it. Returns the entry, or None when removed."""
    cfg = Cfg(root)
    check = " ".join((check or "").split())
    if not check or len(check) > 120:
        raise Refused(
            'Name the check as the pull request shows it, e.g. "workspace / test (windows-latest)".'
        )
    data = _read_json(cfg.exceptions_path)
    if (ticket or "").strip().lower() == "off":
        if data.pop(check, None) is None:
            raise Refused(f"No exception is recorded for {check}.")
        runs._atomic(cfg.exceptions_path, json.dumps(data, indent=1) + "\n")
        return None
    if not ticket or not until:
        raise Refused("An exception needs its ticket and an end date: --ticket <key> --until <YYYY-MM-DD>.")
    t = tickets.load(root, tickets.resolve(root, ticket.strip()))  # an unknown ticket is refused here
    if not DATE_RE.match(until.strip()) or ts(until.strip()) is None:
        raise Refused("Give the end date as YYYY-MM-DD.")
    if until.strip() < now().date().isoformat():
        raise Refused("The end date is in the past.")
    e = {
        "ticket": str(t.get("key") or t["id"]),
        "until": until.strip(),
        "why": " ".join((why or "").split())[:300],
        "by": by,
        "at": now().isoformat(timespec="seconds"),
    }
    data[check] = e
    cfg.run_dir.mkdir(parents=True, exist_ok=True)
    runs._atomic(cfg.exceptions_path, json.dumps(data, indent=1) + "\n")
    return e


def list_exceptions(root: Path) -> dict[str, dict]:
    return _read_json(Cfg(root).exceptions_path)


def record_walk(root: Path, n: int, name: str, verdict: str, line: str, by: str, commit: str = "") -> dict:
    """`orch github release-walk <N> <walk> pass|fail "<line>" --commit <sha>`: a walk helper's result for
    release N, for the commit it walked."""
    cfg = Cfg(root)
    names = [x for x, _ in cfg.walks]
    if name not in names:
        raise Refused(
            f"{name} is not a release walk here "
            f"({', '.join(names) or 'none: orch config set github.release_walks'})."
        )
    if verdict not in ("pass", "fail"):
        raise Refused("The result is pass or fail.")
    text = " ".join((line or "").split())[:300]
    if not text:
        raise Refused("Say in one line what was walked (pass) or the worst problem (fail).")
    if n < 1:
        raise Refused("Give the release number.")
    commit = (commit or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        raise Refused("Give the commit you walked: --commit <sha> (its ticket names it).")
    data = _read_json(cfg.walks_path)
    for k in sorted(data, key=lambda x: int(x) if str(x).isdigit() else 0)[:-20]:  # keep the last 20 releases
        data.pop(k, None)
    e = {
        "verdict": verdict,
        "line": text,
        "commit": commit,
        "by": by,
        "at": now().isoformat(timespec="seconds"),
    }
    data.setdefault(str(n), {})[name] = e
    cfg.run_dir.mkdir(parents=True, exist_ok=True)
    runs._atomic(cfg.walks_path, json.dumps(data, indent=1) + "\n")
    return e


def missing(cfg: Cfg) -> list[str]:
    return [
        k
        for k, v in (
            ("github.release_keeper", cfg.role),
            ("github.release_repo", cfg.repo != "owner/repo" and cfg.repo),
            ("github.release_clone", cfg.clone),
        )
        if not v
    ]


def run(
    root: Path, *, dry_run: bool = False, known: dict[str, str] | None = None, world: World | None = None
) -> dict:
    """One pass: {"off"|"paused", "lines", "did", "state"}. dry_run writes nothing."""
    cfg = Cfg(root)
    if missing(cfg):
        return {"off": True, "missing": missing(cfg)}
    if brake.paused(root) is not None:
        return {"off": False, "paused": True}
    t = tickets.load(
        root, tickets.resolve(root, cfg.role)
    )  # the role ticket was removed: Refused, plain words
    role = str(t.get("key") or t["id"])
    reopened = None
    if t.get("status") == "done" and not dry_run:
        # A person moved the role ticket to Done but its repeat goes on (a repeat survives Done): every
        # card of this pass would be refused ("This ticket is closed") and nothing reaches Home.
        # Open it again.
        tickets.set_status(root, t["id"], "open", tickets.SYSTEM)
        tickets.log(
            root,
            t["id"],
            "The role ticket was Done but its repeat still runs: opened it again so the cards reach you.",
            tickets.SYSTEM,
        )
        reopened = f"{role} was Done while its repeat runs: opened it again"
    st = (
        read_state(cfg)
        if dry_run
        else secreview.load_kept(cfg.state_path, STATE_MAX, "release keeper's state")
    )
    w = world or World(root, cfg, dry=dry_run, known=known)
    try:
        lines = pass_once(w, st, role, hold_text(cfg))
    except (Refused, subprocess.TimeoutExpired, OSError, KeyError, ValueError) as e:
        lines = [f"pass stopped: {e}"]
    if quiet := w.no_answer_line():
        lines.append(quiet)
    if reopened:
        lines.insert(0, reopened)
    if not dry_run:
        _write_state(cfg, st)
    return {"off": False, "paused": False, "role": role, "lines": lines, "did": w.did, "state": st}


def record_deployed(root: Path, spec: str, by: str) -> dict:
    """`orch github release-deployed relay,publish=<commit>`: what production runs after a deploy."""
    cfg = Cfg(root)
    names, _, ref = spec.partition("=")
    parts = [x.strip() for x in names.split(",") if x.strip()]
    if not ref.strip() or not parts or any(x not in cfg.servers for x in parts):
        known = ", ".join(cfg.servers) or "none (orch config set github.release_servers relay,publish)"
        raise Refused(f"Give SERVER=COMMIT with SERVER one of {known}.")
    if cfg.clone is None:
        raise Refused("Set the local clone first: orch config set github.release_clone <folder>")
    w = World(root, cfg)
    r = w._git("rev-parse", "--verify", "-q", f"{ref.strip()}^{{commit}}")
    if r.returncode != 0:
        raise Refused(f"{ref.strip()} is not a commit in {cfg.clone} (fetch first?)")
    sha = r.stdout.strip()
    w.record_deployed(parts, sha, by)
    return {"parts": parts, "sha": sha}


def green_status(root: Path) -> dict:
    """`orch github develop-green`: the last fully green develop commit and how far develop is ahead of it."""
    cfg = Cfg(root)
    if cfg.clone is None:
        raise Refused("Set the local clone first: orch config set github.release_clone <folder>")
    w = World(root, cfg)
    h = w.heads()
    ahead = 0
    if h.get("green"):
        r = w._git("rev-list", "--count", f"{h['green']}..{h['develop']}")
        ahead = int(r.stdout.strip() or 0) if r.returncode == 0 else 0
    return {
        "green": h.get("green"),
        "develop": h["develop"],
        "ahead": ahead,
        "unreleased": len(h["unreleased"]),
    }


def green_text(res: dict) -> str:
    if not res.get("green"):
        return f"No develop commit is fully green yet (develop is at {res['develop'][:8]})."
    if res["green"] == res["develop"]:
        return f"Develop is green: {res['green'][:8]} is the newest commit and its checks all passed."
    return (
        f"Last green develop commit: {res['green'][:8]}; develop is {res['ahead']} commit(s) ahead, "
        "still being checked. Releases are cut from the green one."
    )


def text(res: dict, dry_run: bool = False) -> str:
    if res.get("off"):
        return (
            "The release keeper is off here. Turn it on: orch config set "
            + ", ".join(res.get("missing") or [])
            + " (see orch github release --help)"
        )
    if res.get("paused"):
        return "Automation is paused here: the release keeper did nothing. Turn it back on: orch resume."
    head = ["Dry run, nothing written."] if dry_run else []
    verb = "would" if dry_run else "did"  # act() lists a step before it skips it on a dry run
    return "\n".join(head + list(res.get("lines") or []) + [f"  {verb}: {d}" for d in res.get("did") or []])
