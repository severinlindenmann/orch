"""Merge a GitHub pull request when a person approves a merge card (orch ask --link --open PR --merge).

The merge runs with the person's OWN GitHub login: the one the GitHub command line (gh) is signed in with
on this computer. Token variables a helper's environment may carry (GH_TOKEN, GITHUB_TOKEN, ...) are
dropped, so a helper's account never does the merge. GitHub itself decides who may merge (branch rules);
a refusal comes back to the person in plain words. Only review.decide/change and `orch ref merge` call
merge(), after the person check. checks() only reads (orch needs uses it for a finished ticket whose pull
request is still open).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import time

from orch import diag, ghlimit
from orch.errors import Refused

PR_URL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]{1,9}")
# gh reads these before its own sign-in; a helper's environment may set them for a helper account
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")


class MergeFailed(Refused):
    """GitHub (or the pull request itself) refused the merge: the review card sends it back to the helper."""


class OwnPullRequest(Refused):
    """ORCH-1118 (#2829, 25 Nov): the person who clicked Merge wrote the pull request and the branch rules
    want a review, which GitHub never takes from a pull request's own author. Nothing was tried on GitHub.
    `base` is the branch it goes into, so the caller can tell whether the merge queue takes it from here."""

    def __init__(self, text: str, base: str = ""):
        super().__init__(text)
        self.base = base


class GitHubUnreachable(Refused):
    """GitHub gave no answer (connection refused, timeout, no network, a 5xx): nothing was refused, so a
    merge card stays open and the person presses Merge again (ORCH-1415). Never a MergeFailed."""


class BaseMoved(Refused):
    """Another merge landed in the same seconds (ORCH-6718, #7328): nothing is wrong with this pull request,
    so merge() tries again. Still so at the end: the card stays open. Never a MergeFailed. `reviewed`: this
    try added the person's review already."""

    def __init__(self, text: str, reviewed: bool = False):
        super().__init__(text)
        self.reviewed = reviewed


# exactly GitHub's words; "Head branch was modified" (a new commit) stays a refusal
BASE_MOVED = re.compile(r"\bBase branch was modified\. Review and try the merge again\b")
# ORCH-1415 (22 Nov: a blip of under a minute turned a Merge click into "Send back: Merge failed"): words gh
# prints when it got no answer from GitHub. A real refusal (not mergeable, a rule, a conflict) has none.
NET_ERROR = re.compile(
    r"dial tcp|connection refused|connection reset|connection timed out|i/o timeout|tls handshake timeout"
    r"|no such host|network is unreachable|could not resolve host|temporary failure in name resolution"
    r"|error connecting to|check your internet connection|unexpected eof|context deadline exceeded"
    r"|HTTP 5[0-9][0-9]\b|\b50[234] (?:bad gateway|service unavailable|gateway time-?out)"
    r"|something went wrong while executing your query|proxyconnect tcp|:\s*EOF\s*$",
    re.I | re.M,
)
UNREACHABLE = "GitHub did not answer; press Merge again."
# seconds in which a Merge click starts new tries while GitHub gives no answer. A refused connection fails at
# once; a try of slow timeouts can take about 130 s more, so the pages wait 300 s for a card answer.
RETRY_FOR = 120
RETRY_PHONE = 30  # a phone answer is applied by the relay inbox, which must not stand still for minutes
RETRY_WAITS = (3, 6, 12, 24, 30)  # pause before each next try; the last one repeats until RETRY_FOR is used
TURN_WAIT = 10  # seconds a merge waits for another click's merge on this computer, then it goes anyway


def unreachable(cp: subprocess.CompletedProcess) -> bool:
    """True when a gh call failed because GitHub gave no answer (not because GitHub said no)."""
    return cp.returncode != 0 and NET_ERROR.search(f"{cp.stderr or ''}\n{cp.stdout or ''}") is not None


def _answered(cp: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    """cp, unless GitHub gave no answer: then GitHubUnreachable, which the merge tries again."""
    if unreachable(cp):
        raise GitHubUnreachable(UNREACHABLE)
    return cp


OPEN_IT = "Open the pull request and merge it there."
JQ_VIEW = '[.state, (.reviewDecision // ""), .headRefOid, (.author.login // ""), .baseRefName] | @tsv'
SHA = re.compile(r"[0-9a-f]{40}")
CHANGED = "The pull request changed after the card was made. Ask the helper for a new card."
REVIEW_BODY = "Merge clicked on the orch card."
OWN_PR = (
    "GitHub does not let you approve your own pull request, so it goes to the merge queue, which approves "
    "and merges it once its checks are green."
)
NO_GH = "The merge needs the GitHub command line (gh) signed in with your own account. " + OPEN_IT


def is_pr_url(url) -> bool:
    return isinstance(url, str) and PR_URL.fullmatch(url) is not None


def own_env() -> dict:
    """This process's environment without any GitHub token variable: gh then uses its own sign-in."""
    return {k: v for k, v in os.environ.items() if k not in TOKEN_VARS}


def _gh(gh: str, args: list[str], timeout: int, about: str = "") -> subprocess.CompletedProcess:
    """gh as the person (no helper token); about: owner/repo when the call does not name it (api user)."""
    try:
        return _as_account(gh, args, own_env(), lambda env: _run(gh, args, timeout, env), about)
    except subprocess.TimeoutExpired:
        raise GitHubUnreachable(
            "GitHub did not answer in time. Try again in a minute, or " + OPEN_IT.lower()
        ) from None
    except OSError:
        raise Refused(NO_GH) from None


def _run(gh: str, args: list[str], timeout: int, env: dict | None) -> subprocess.CompletedProcess:
    """One gh call; env None: this process's own environment."""
    return subprocess.run(
        [gh, *args], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, stdin=subprocess.DEVNULL,
    )  # fmt: skip


# ------------------------------------------------------------------ several GitHub logins (ORCH-3958)
#
# gh can be signed in to github.com with several accounts, but uses only the active one. A person with a
# personal and a work account then got "Could not resolve to a Repository" for the work repositories on a
# merge card. When that happens, the person's other gh logins on this computer are tried, one call at a
# time (GH_TOKEN for that call only; the token is never written down or shown), and the login that could see
# the repository is remembered per owner (user or organization) in the orch home: github-accounts.json, also
# set by hand with `orch config set github.accounts <owner>=<login>`. Helper token variables are still never
# used for a person's call (_gh): only the person's own gh logins.

ACCOUNTS_FILE = "github-accounts.json"
# what gh says when the account it used cannot see the repository (a private one of another owner)
NO_ACCESS = re.compile(r"Could not resolve to a Repository", re.I)
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
OWNER = LOGIN  # a user or organization name follows the same rule
_OWNER_IN = re.compile(r"(?:^https://github\.com/|^repos/)([A-Za-z0-9-]{1,39})/[A-Za-z0-9_.-]+")
GH_HOST = "github.com"


def _owner_of(args: list[str]) -> str | None:
    """The owner of the repository a gh call is about (a pull request address or a repos/... API path)."""
    for a in args:
        m = _OWNER_IN.match(str(a))
        if m:
            return m[1].lower()
    return None


def _accounts_path():
    from orch import addons

    return addons.home() / ACCOUNTS_FILE


def accounts() -> dict[str, str]:
    """{owner: login} this computer remembers; {} when there is none or no usable orch home."""
    try:
        doc = json.loads(_accounts_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, Refused):
        return {}
    if not isinstance(doc, dict):
        return {}
    return {
        k.lower(): v
        for k, v in doc.items()
        if isinstance(k, str) and isinstance(v, str) and OWNER.fullmatch(k) and LOGIN.fullmatch(v)
    }


def set_account(owner: str, login: str | None) -> dict[str, str]:
    """Remember (login) or forget (None or "") which gh sign-in reads `owner`'s repositories here."""
    from orch import config

    owner = (owner or "").strip().lower()
    if not OWNER.fullmatch(owner):
        raise Refused("Give the GitHub owner (user or organization) as owner=login, e.g. acme=pat-work.")
    login = (login or "").strip()
    if login and not LOGIN.fullmatch(login):
        raise Refused("That is not a GitHub login.")
    doc = accounts()
    if login:
        doc[owner] = login
    else:
        doc.pop(owner, None)
    config._write_private(_accounts_path(), doc)
    _SEEN.pop(owner, None)  # the file says it now
    return doc


# this process's own memory (a dashboard runs for days): the login per owner that answered last, also when
# the file could not be written, and each login's token, read once from gh's store (dropped on a refusal)
_SEEN: dict[str, str] = {}
_TOKENS: dict[str, str] = {}
# what gh says when a remembered sign-in's token no longer works
BAD_TOKEN = re.compile(r"Bad credentials|HTTP 401|authentication required", re.I)


def remembered(owner: str) -> str | None:
    """The gh login the calls about `owner`'s repositories use here, None: gh's active one."""
    owner = owner.lower()
    return accounts().get(owner) or _SEEN.get(owner)  # a person's own setting comes first


def _logins(gh: str) -> list[str]:
    """The github.com accounts gh is signed in with here, the active one first ([] when it cannot say)."""
    env = own_env()
    try:
        v = _run(gh, ["auth", "status", "--hostname", GH_HOST, "--json", "hosts"], 10, env)
        rows = (json.loads(v.stdout or "{}").get("hosts") or {}).get(GH_HOST) or []
        found = [
            (not r.get("active"), r["login"])
            for r in rows
            if isinstance(r, dict) and isinstance(r.get("login"), str) and LOGIN.fullmatch(r["login"])
        ]
        if found:
            return [login for _, login in sorted(found, key=lambda x: x[0])]
        # an older gh has no --json here: its text names every account and marks the active one
        v = _run(gh, ["auth", "status", "--hostname", GH_HOST], 10, env)
    except (subprocess.TimeoutExpired, OSError, ValueError, AttributeError):
        return []
    logins, active, cur = [], None, None
    for line in f"{v.stdout or ''}\n{v.stderr or ''}".splitlines():
        m = re.search(r"account ([A-Za-z0-9-]{1,39})\b", line)
        if m:
            cur = m[1]
            if cur not in logins:
                logins.append(cur)
        elif cur and re.search(r"Active account:\s*true", line, re.I):
            active = cur
    if active is None and len(logins) > 1:
        return []  # cannot tell the active one: try nothing rather than the wrong order
    return [*([active] if active else []), *(x for x in logins if x != active)]


def _login_env(gh: str, login: str) -> dict | None:
    """This process's environment with only `login`'s github.com gh token in it; None: gh has none."""
    env = {**own_env(), "GH_HOST": GH_HOST}  # the token is github.com's: never sent to another host
    token = _TOKENS.get(login)
    if token is None:
        try:
            v = _run(gh, ["auth", "token", "--hostname", GH_HOST, "--user", login], 10, own_env())
        except (subprocess.TimeoutExpired, OSError):
            return None
        token = (v.stdout or "").strip()
        if v.returncode != 0 or not token or any(c.isspace() for c in token):
            return None
        _TOKENS[login] = token
    return {**env, "GH_TOKEN": token}


def _no_access(cp: subprocess.CompletedProcess) -> bool:
    return cp.returncode != 0 and NO_ACCESS.search(f"{cp.stderr or ''}\n{cp.stdout or ''}") is not None


def _as_account(
    gh: str, args: list[str], env: dict | None, run, about: str = ""
) -> subprocess.CompletedProcess:
    """run(env) with the gh sign-in that can see the repository the call is about: the remembered one first,
    else gh's active one; when that cannot see the repository, each other sign-in of the person in turn,
    and the first that can is remembered. The first answer stands when none can."""
    owner = _owner_of(args) or _owner_of([f"repos/{about}"] if about else [])
    if owner is None or any(k in (os.environ if env is None else env) for k in TOKEN_VARS):
        return run(env)  # a helper's token reads as itself: the person's logins only for the person's calls
    saved = remembered(owner)
    tried: set[str] = set()
    if saved:
        tried.add(saved.lower())
        senv = _login_env(gh, saved)
        if senv is not None:
            got = run(senv)
            bad = got.returncode != 0 and BAD_TOKEN.search(f"{got.stderr or ''}\n{got.stdout or ''}")
            if bad:
                _TOKENS.pop(saved, None)  # signed out or renewed: read it again next time
            if not bad and not _no_access(got):
                return got
        _SEEN.pop(owner, None)
    first = run(env)
    if not _no_access(first):
        return first
    logins = _logins(gh)
    if logins:
        tried.add(logins[0].lower())  # the active one already answered `first`
    for login in logins:
        if login.lower() in tried:
            continue
        tried.add(login.lower())
        lenv = _login_env(gh, login)
        if lenv is None:
            continue
        try:
            got = run(lenv)
        except subprocess.TimeoutExpired:
            continue  # keep the clear answer of the first try
        if got.returncode == 0:
            _SEEN[owner] = login
            try:
                set_account(owner, login)
            except (OSError, Refused):
                pass  # still answered; only not remembered on disk
            diag.log("ghmerge.account", "info", owner=owner, login=login)
            return got
    return first


def _first_line(text: str) -> str:
    line = next((x.strip() for x in (text or "").splitlines() if x.strip()), "no reason given")
    return line.removeprefix("X ").removeprefix("! ")[:200]


def _parts(url: str) -> tuple[str, str]:
    """(owner/repo, number) of a pull request address."""
    m = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/([0-9]+)", url)
    if m is None:
        raise Refused("A merge card needs a GitHub pull request address.")
    return m[1], m[2]


def _view(gh: str, url: str, env_own: bool) -> tuple[str, str, str, str, str]:
    """(state, review decision, head commit, author's login, base branch) of the pull request."""
    fields = "state,reviewDecision,headRefOid,author,baseRefName"
    args = ["pr", "view", url, "--json", fields, "--jq", JQ_VIEW]
    v = _answered(_gh(gh, args, 15)) if env_own else _gh_plain(gh, args, 15)
    if v.returncode != 0:
        raise Refused(f"GitHub did not show the pull request: {_first_line(v.stderr)}. {OPEN_IT}")
    state, review, head, author, base = ([*v.stdout.rstrip("\r\n").split("\t"), "", "", "", ""])[:5]
    if not SHA.fullmatch(head):
        raise Refused(f"GitHub did not show the pull request's newest commit. {OPEN_IT}")
    return state, review, head, author, base


def _gh_plain(gh: str, args: list[str], timeout: int) -> subprocess.CompletedProcess:
    """Reading only, with whatever login this process has (a helper's is fine to read)."""
    try:
        return _as_account(gh, args, None, lambda env: _run(gh, args, timeout, env))
    except subprocess.TimeoutExpired:
        raise Refused("GitHub did not answer in time. Try again in a minute.") from None
    except OSError:
        raise Refused("--merge needs the GitHub command line (gh) to read the pull request.") from None


JSON_CHECKS = "state,isDraft,baseRefName,headRefOid,statusCheckRollup"
PASSED = ("SUCCESS", "SKIPPED", "NEUTRAL")


# The Windows check of a commit whose test computer had too little memory for the full set (ORCH-6645): the
# short set passed and GitHub shows it yellow, for good. A status that is still running has no such link.
WINDOWS_STATUS = "windows (winvm)"
NOT_FULL_ANCHOR = (
    "/docs/ci-checks.md#windows-not-fully-checked"  # the end of e2e/winvm/dispatch.py NOT_FULL_URL
)


def short_windows(c: dict) -> bool:
    """A yellow Windows result that is final: nothing waits for it, and it is neither a pass nor a failure."""
    return (
        c.get("context") == WINDOWS_STATUS
        and c.get("state") == "PENDING"
        and str(c.get("targetUrl") or "").endswith(NOT_FULL_ANCHOR)
    )


def _newest(rollup: list) -> list:
    """One entry per check: GitHub lists every run of a workflow on the commit (a first run made while the
    pull request was a draft, the full run after), and only the newest run of a check counts. A Windows check
    that is yellow for good (short_windows) is not among them."""
    last: dict = {}
    for n, c in enumerate(rollup):
        if not isinstance(c, dict):
            return rollup
        key = (c.get("workflowName"), c.get("name") or c.get("context") or n)
        when = str(c.get("startedAt") or "")
        if key not in last or when >= last[key][0]:
            last[key] = (when, c)
    return [c for _, c in last.values() if not short_windows(c)]


def passed(rollup) -> bool:
    """True when every check of a pull request has finished, none failed and at least one succeeded."""
    if not isinstance(rollup, list) or not rollup:
        return False
    good = 0
    for c in _newest(rollup):
        if not isinstance(c, dict):
            return False
        if "state" in c and "status" not in c:  # a commit status (no run): SUCCESS or not
            word = c.get("state")
        elif c.get("status") != "COMPLETED":
            return False
        else:
            word = c.get("conclusion")
        if word not in PASSED:
            return False
        good += word == "SUCCESS"
    return good > 0


def failed_names(rollup) -> list[tuple[str, str]] | None:
    """(full name, conclusion) of each check that did not pass (newest run of each), or None while one still
    runs or the rollup cannot be judged. A release with named exceptions (ORCH-178) merges by itself only when
    every check here is excused."""
    if not isinstance(rollup, list) or not rollup:
        return None
    failed = []
    for c in _newest(rollup):
        if not isinstance(c, dict):
            return None
        if "state" in c and "status" not in c:
            word = c.get("state")
            if word == "PENDING":
                return None
        elif c.get("status") != "COMPLETED":
            return None
        else:
            word = c.get("conclusion")
        if word not in PASSED:
            failed.append((str(c.get("name") or c.get("context") or ""), str(word)))
    return failed


# Flaky checks taken out of the merge queue run in this workflow file (ORCH-2363): never required, so its
# checks never count for a pull request, red or still running (ORCH-2399: release 52's Merge click refused
# over them). Told by the workflow FILE of the run, which GitHub sets, never by the display name, which any
# workflow can carry.
QUARANTINE_FILE = "quarantine.yml"
QUARANTINE_NAME = "quarantine"  # its display name: only the reason to ask GitHub, never the proof
# The known-flaw check of the held package versions (ORCH-6325) is never required either; it runs on develop.
FLAWS_FILE = "known-flaws.yml"
FLAWS_NAME = "known-flaws"
NEVER_REQUIRED = {QUARANTINE_NAME: QUARANTINE_FILE, FLAWS_NAME: FLAWS_FILE}
RUN_OF = re.compile(r"/actions/runs/([0-9]{1,20})(?:/|$)")


def without_quarantine(rollup, repo: str, head: str, read):
    """`rollup` without the checks of the never required workflows' runs (quarantine, known-flaws) on the
    commit `head`. `read(args, timeout)` runs gh. GitHub is asked (one read per such workflow) only while a
    check that is not green carries that workflow's name and belongs to an Actions run, so an ordinary pull
    request costs nothing more; the answer, the runs of the workflow FILE, decides. On any doubt (no answer,
    an odd answer) its checks stay: nothing is excused by mistake."""
    if not isinstance(rollup, list) or not all(isinstance(c, dict) for c in rollup) or passed(rollup):
        return rollup
    if not SHA.fullmatch(str(head or "")):
        return rollup
    runs = [m[1] if (m := RUN_OF.search(str(c.get("detailsUrl") or ""))) else "" for c in rollup]
    ids: set[str] = set()
    for name, file in NEVER_REQUIRED.items():
        if not any(
            run and c.get("workflowName") == name and not passed([c])
            for run, c in zip(runs, rollup, strict=True)
        ):
            continue
        got = read(
            ["api", f"repos/{repo}/actions/workflows/{file}/runs?head_sha={head}&per_page=100",
             "--jq", ".workflow_runs[].id"],
            15,
        )  # fmt: skip
        if got.returncode == 0:  # else: also a repository without that workflow (404)
            ids |= {x.strip() for x in got.stdout.split() if x.strip().isdigit()}
    return [c for c, run in zip(rollup, runs, strict=True) if run not in ids] if ids else rollup


def checks(url: str) -> dict | None:
    """What GitHub says about a pull request now, read-only, with whatever login this process has:
    {"state": OPEN|MERGED|CLOSED, "head": <newest commit>, "green": <open, not a draft, checks passed>,
    "failed": <names of the failed checks once every check finished on an open pull request that is no draft,
    else None>, "draft": <open and a draft>, "base": <the branch it goes into, "" when not said>}. The
    quarantine workflow's checks do not count (without_quarantine).
    None when it cannot be read (no gh, not signed in, no network): the caller then shows nothing."""
    gh = shutil.which("gh")
    if gh is None or not is_pr_url(url):
        return None
    try:
        v = _gh_plain(gh, ["pr", "view", url, "--json", JSON_CHECKS], 15)
        data = json.loads(v.stdout) if v.returncode == 0 else None
    except (Refused, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("state"), str):
        return None
    head = data.get("headRefOid")
    if not isinstance(head, str) or not SHA.fullmatch(head):
        return None
    ready = data["state"] == "OPEN" and data.get("isDraft") is False
    rollup = data.get("statusCheckRollup")
    if ready:
        try:
            rollup = without_quarantine(rollup, _parts(url)[0], head, lambda a, t: _gh_plain(gh, a, t))
        except Refused:
            pass
    green = ready and passed(rollup)
    return {
        "state": data["state"],
        "head": head,
        "green": green,
        "failed": failed_names(rollup) if ready else None,
        "draft": data["state"] == "OPEN" and data.get("isDraft") is True,
        "base": str(data.get("baseRefName") or ""),
    }


MERGE_COMMIT = re.compile(r"Merge pull request #([0-9]{1,9}) from ")
MAX_ITEMS = 40


def checks_state(rollup) -> tuple[str, str]:
    """(tone, plain words) of a pull request's checks (ORCH-183): ("done", "All 18 checks passed"),
    ("working", "3 of 18 checks still running"), ("failed", "1 check failed: lint"). The newest run of each
    check counts, as in passed()."""
    if not isinstance(rollup, list) or not rollup:
        return "working", "No checks have run yet"
    runs = [c for c in _newest(rollup) if isinstance(c, dict)]
    yellow = any(isinstance(c, dict) and short_windows(c) for c in rollup)
    if yellow and not runs:
        return "working", "Windows not fully checked, no other check has run yet"
    failed, running = [], 0
    for c in runs:
        if "state" in c and "status" not in c:
            word = c.get("state")
            if word == "PENDING":
                running += 1
                continue
        elif c.get("status") != "COMPLETED":
            running += 1
            continue
        else:
            word = c.get("conclusion")
        if word not in PASSED:
            failed.append(str(c.get("name") or c.get("context") or "a check")[:60])
    if failed:
        n = len(failed)
        return "failed", f"{n} check{'' if n == 1 else 's'} failed: " + ", ".join(failed[:3]) + (
            " …" if n > 3 else ""
        )
    if running:
        return "working", f"{running} of {len(runs)} checks still running"
    words = f"All {len(runs)} checks passed" if len(runs) > 1 else "The check passed"
    if yellow:  # said, never counted as a pass
        words += ", Windows not fully checked"
    return "done", words


def summary(url: str, head: str) -> dict | None:
    """What a merge card shows (ORCH-183, owner 17 Nov: "the address is a link, not the content"), read
    once when the card is made, with whatever login this process has: {"title", "base", "checks" (plain
    words), "items": [{"pr": n, "title"}], "other": commits that are no pull request merge}. Items come from
    merge commit headlines, which a commit author writes: GitHub's own titles, never a ticket alone, and the
    count of other commits is always shown. None when GitHub cannot be read or the newest commit is no longer
    `head` (the commit the click merges): the card then shows only that commit."""
    gh = shutil.which("gh")
    if gh is None or not is_pr_url(url):
        return None
    try:
        v = _gh_plain(
            gh, ["pr", "view", url, "--json", "title,baseRefName,headRefOid,commits,statusCheckRollup"], 20
        )
        data = json.loads(v.stdout) if v.returncode == 0 else None
    except (Refused, ValueError):
        return None
    if not isinstance(data, dict) or data.get("headRefOid") != head:
        return None
    items, seen, other = [], set(), 0
    for c in data.get("commits") or []:
        if not isinstance(c, dict):
            continue
        m = MERGE_COMMIT.match(str(c.get("messageHeadline") or ""))
        if not m or m[1] in seen:
            other += 1
            continue
        seen.add(m[1])
        title = next((x.strip() for x in str(c.get("messageBody") or "").splitlines() if x.strip()), "")
        items.append({"pr": int(m[1]), "title": title[:200]})
    rollup = data.get("statusCheckRollup")
    try:  # the card says what the Merge click will judge
        rollup = without_quarantine(rollup, _parts(url)[0], head, lambda a, t: _gh_plain(gh, a, t))
    except Refused:
        pass
    return {
        "title": str(data.get("title") or "")[:200],
        "base": str(data.get("baseRefName") or "")[:100],
        "checks": checks_state(rollup),
        "items": items[:MAX_ITEMS],
        "more": max(0, len(items) - MAX_ITEMS),
        "other": other,
    }


# A pull request that changes a CI workflow (ORCH-305, owner 17 Nov, option A): the helper account may push
# it, GitHub holds it until the owner approves (CODEOWNERS), and the owner's Merge card shows these checks of
# the lines it adds. A finding is said, never a reason to refuse: the owner decides. It reads lines, not YAML:
# the patterns match anywhere in a line (flow style `{uses: x}` and quoted keys too), and the card never says
# more than "nothing found in the added lines".
# ORCH-429 (owner 18 Nov): the card also shows the changed lines themselves, each risky added line marked
# (red on the card), tokens and downloads piped into a shell count too, and a change is labelled "Safe to
# merge" when a script check finds nothing: no finding in the added lines, and every changed workflow, read
# whole at the checked commit, declares its permissions, writes nothing, reads no secret and runs on no risky
# trigger. The label is words on the card only: the owner still clicks Merge.
WORKFLOW_DIR = ".github/workflows/"
ACTIONS_DIR = ".github/actions/"
SECRET = re.compile(  # GitHub's expressions ignore case: ${{ SECRETS.KEY }} is a secret too
    r"\bsecrets\s*(?:\.\s*([A-Za-z_][A-Za-z0-9_]*)|\[|\))|\bsecrets['\"]?\s*:\s*['\"]?(inherit)\b", re.I
)
PERMISSION = re.compile(r"\bpermissions['\"]?\s*:|:\s*['\"]?write\b|\bwrite-all\b")
WRITES = re.compile(r":\s*['\"]?write\b|\bwrite-all\b")
TOP_PERMISSIONS = re.compile(r"^['\"]?permissions['\"]?\s*:", re.M)  # at the top: for every job
USES = re.compile(r"\buses['\"]?\s*:\s*['\"]?([^\s'\",}\]#]+)")
TOKEN = re.compile(r"\b(github\s*(?:\.\s*token\b|\[\s*['\"]token))|\b(\w*token\w*)\b", re.I)
_FETCH = r"\b(?:curl|wget)\b"
_RUNNER = r"(?:(?:sudo|env|command|exec|nohup|xargs|time)\b(?:\s+-\S+)*\s+)*"
_SHELL = rf"{_RUNNER}['\"]?(?:\S*/)?(?:(?:ba|z|da|k|fi)?sh|python\d?(?:\.\d+)?|perl|ruby|node|pwsh|iex)\b"
PIPE_SHELL = re.compile(  # a pipe anywhere after the download: | tee x | bash, | env bash, | "bash"
    rf"{_FETCH}.*\|\s*{_SHELL}|\b(?:ba|z)?sh\s+<\(\s*{_FETCH}|\b(?:ba|z)?sh\s+-c\s+['\"]?\$\(\s*{_FETCH}",
    re.I,
)
# What could hide a word from these line checks, so a file with it is never read-only: YAML escapes, tags
# (also `${{ !x }}`, a word too many), anchors and aliases.
ESCAPES = re.compile(r"\\[uUx0-9]|!!|(?:^|[:\[{,-])\s*!\S|(?:^|[\s:\[{,-])[&*][A-Za-z_]", re.M)
TOP_LINE = re.compile(
    r"(?:#|---|\.\.\.|['\"]?[A-Za-z_][\w-]*['\"]?\s*:)"
)  # a line at the top: key or comment
SAFE_NAME = re.compile(r"[A-Za-z0-9._/-]+")  # a workflow name read whole (never a query in the address)
COMPARE_MAX = 300  # GitHub's compare lists at most this many files: more could hide a workflow
OWN_ACTIONS = ("./", "actions/", "github/")
RISKY_TRIGGERS = ("pull_request_target", "workflow_run")
MAX_FINDINGS = 6
MAX_LINES = 30  # what a card's diff box holds (review.DOC_EXTRA "diff")
MAX_WHOLE = 10  # changed workflows read whole at the checked commit for the "Safe to merge" label
SAFE_WORDS = (
    "Safe to merge: every changed workflow says at its top that its jobs only read, and no added line "
    "reads a secret or token, gives more rights, uses an outside action, runs on a risky trigger or runs a "
    "download in a shell."
)


def is_workflow(path) -> bool:
    return isinstance(path, str) and path.startswith(WORKFLOW_DIR) and path.endswith((".yml", ".yaml"))


def is_action(path) -> bool:
    """A local action the workflows can run (`uses: ./...`): its change counts like a workflow's."""
    return isinstance(path, str) and (
        path.startswith(ACTIONS_DIR) or path.rsplit("/", 1)[-1] in ("action.yml", "action.yaml")
    )


def _is_ci(path) -> bool:
    return is_workflow(path) or is_action(path)


MOVED = ("RENAMED",)  # gh's changeType of a file moved from another path (a copy leaves the old one)
FILES_SHOWN = 100  # gh's file list of a pull request ends here
OWNERS_FILES = ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS")  # where GitHub reads code owners


def files_cut(v: dict) -> bool:
    """The pull request's file list may lack some: gh gave as many as it ever lists, and the whole list could
    not be read (whoever read it whole sets filesWhole)."""
    files = v.get("files")
    return isinstance(files, list) and len(files) >= FILES_SHOWN and v.get("filesWhole") is not True


def changed_paths(files: list) -> list[str] | None:
    """Every path the pull request changes: each file's path and, for a renamed one, the path it came from
    (gh lists only the new one; moving a workflow away changes the workflow folder, ORCH-3815). None when a
    renamed file has no old path, so the caller fails closed."""
    out = []
    for f in files:
        if not isinstance(f, dict):
            continue
        out.append(str(f.get("path") or ""))
        if f.get("changeType") in MOVED:
            old = f.get("previousPath")
            if not isinstance(old, str) or not old:
                return None
            out.append(old)
    return out


def owned_ci(paths: list[str]) -> bool:
    """One of them is in the folders .github/CODEOWNERS names: the CI workflows and the actions they run."""
    return any(p.startswith((WORKFLOW_DIR, ACTIONS_DIR)) for p in paths)


def owner_change(v: dict) -> bool:
    """The pull request changes a CI workflow, an action in .github/actions/ (ORCH-5187) or the code
    owners file (or its file list could not be read whole, so one could be among them): GitHub holds it
    for the code owner, so a person merges it (ORCH-305): a merge queue only checks it, and the Merge
    unblocker asks (#6948). In one with more files than gh lists, an action in another folder asks a
    person too, as it did when every such pull request went to a person (ORCH-6186)."""
    files = v.get("files")
    if not isinstance(files, list) or files_cut(v):  # not listed, or a workflow could be in the rest
        return True
    changed = changed_paths(files)
    if changed is None:  # a file was renamed from a path GitHub did not say: it could have been a workflow
        return True
    if len(files) >= FILES_SHOWN and any(is_action(p) for p in changed):
        return True
    return owned_ci(changed) or any(p in OWNERS_FILES for p in changed)


def line_risks(text: str) -> list[tuple[str, str, bool]]:
    """What one added workflow line does that the owner should see: [(finding words, short mark, blocks the
    "Safe to merge" label)]. Comments count too: a word too many is cheaper than one missed."""
    out: list[tuple[str, str, bool]] = []
    for m in SECRET.finditer(text):
        if (m[1] or "").upper() != "GITHUB_TOKEN":  # named below as a token
            out.append(("passes all secrets on" if m[2] else f"reads a secret ({m[1] or 'all secrets'})",
                        "secret", True))  # fmt: skip
    for m in TOKEN.finditer(text):  # GitHub's own token too: it can still send out what the job reads
        name = "github.token" if m[1] else m[2]
        out.append((f"uses a token ({name[:60]})", "token", True))
    if PERMISSION.search(text):
        # a line that only narrows rights (contents: read) leaves the label to the whole-file check
        out.append(
            ("changes what a job may do on GitHub (permissions)", "permissions", bool(WRITES.search(text)))
        )
    for u in USES.finditer(text):
        if not u[1].startswith(OWN_ACTIONS):
            out.append((f"uses an action from outside GitHub: {u[1][:80]}", "outside action", True))
    for trigger in RISKY_TRIGGERS:
        if re.search(rf"\b{trigger}\b", text):
            out.append((f"runs on {trigger}, which has more rights than a pull request run", "risky trigger",
                        True))  # fmt: skip
    if PIPE_SHELL.search(text):
        out.append(("runs a download straight in a shell", "download run in a shell", True))
    return out


def whole_is_read_only(text) -> bool:
    """A whole workflow file (at the checked commit) whose jobs can only read: it says its permissions at the
    top, the word write is nowhere, it reads no secret but GitHub's own token, runs on no risky trigger,
    downloads nothing (curl, wget), is one YAML document, and has no escape, tag, anchor, open quote or
    bracket going on over lines that could hide a word.
    Lines, not YAML, like the rest of the check: when in doubt it is not read-only."""
    if not isinstance(text, str) or not TOP_PERMISSIONS.search(text) or ESCAPES.search(text):
        return False
    # the word write anywhere (a folded `>` value or a comment could move it off its key's line), any download
    if re.search(r"\bwrite(?:-all)?\b", text, re.I) or re.search(_FETCH, text, re.I):
        return False
    started = False
    for line in text.splitlines():
        top = line[:1].strip()
        if top and not TOP_LINE.match(line):
            return False  # text at the top that is no key: a quoted value going on over lines
        if re.match(r"(?:---|\.\.\.)(?:\s|$)", line) and started:
            return False  # a second YAML document
        started = started or bool(top and not line.startswith(("#", "---")))
        if line.replace('\\"', "").count('"') % 2 or line.count("'") % 2:
            return False  # an open quote could carry a fake "permissions:" line (an apostrophe too: no label)
        flow = re.sub(r"\$\{\{.*?\}\}", "", line)
        if flow.count("{") != flow.count("}") or flow.count("[") != flow.count("]"):
            return False  # a { or [ going on over lines
    if any((m[1] or "").upper() != "GITHUB_TOKEN" for m in SECRET.finditer(text)):
        return False
    return not any(re.search(rf"\b{t}\b", text) for t in RISKY_TRIGGERS)


def _pick_lines(lines: list[dict]) -> list[dict]:
    """At most MAX_LINES changed lines in their order: every marked line is kept first, then the others."""
    if len(lines) <= MAX_LINES:
        return lines
    keep = {i for i, x in enumerate(lines) if x.get("risk")}
    keep = set(sorted(keep)[:MAX_LINES])
    for i in range(len(lines)):
        if len(keep) >= MAX_LINES:
            break
        keep.add(i)
    return [x for i, x in enumerate(lines) if i in keep]


def check_workflows(files: list, whole: dict | None = None) -> dict | None:
    """The check of a pull request's changed files as GitHub lists them ({filename, status, additions,
    deletions, patch}): {"files": [{"name", "add", "del"}], "findings": [plain words], "more", "lines": [{op,
    text, file, risk?}], "lines_more", "safe"} for the CI workflow files among them, None when it changes
    none. Only added lines count: a new secret or token, a permissions change, an action from outside
    GitHub's own, a trigger that runs with more rights, a download run in a shell, a file without a patch.
    `whole` maps a workflow's name to its text at the checked commit (None: not read); without it nothing is
    "safe"."""
    shown, found, lines = [], [], []
    blocked = False
    whole = whole if isinstance(whole, dict) else {}

    def say(text: str) -> None:
        if text not in found:
            found.append(text)

    for f in files if isinstance(files, list) else []:
        if not isinstance(f, dict) or not (_is_ci(f.get("filename")) or _is_ci(f.get("previous_filename"))):
            continue
        name = str(f.get("filename"))
        if not is_workflow(name) and not is_workflow(f.get("previous_filename")):
            say(f"changes an action the workflows run: {name[:80]}")
            blocked = True
        shown.append({"name": name, "add": int(f.get("additions") or 0), "del": int(f.get("deletions") or 0)})
        if f.get("status") == "removed" or not whole_is_read_only(whole.get(name)):
            blocked = True  # a removed workflow may have been a check: the owner looks
        patch = f.get("patch")
        if not isinstance(patch, str):
            if f.get("status") != "removed":
                say(f"{name.removeprefix(WORKFLOW_DIR)} is too big to check here: open it")
                blocked = True
            continue
        for line in patch.splitlines():
            if line.startswith(("+++", "---")) or not line.startswith(("+", "-")):
                continue
            text = line[1:]
            shown_text = text.rstrip()
            if len(shown_text) > 200:  # both ends: what makes a long line risky is often at its end
                shown_text = shown_text[:120] + " … " + shown_text[-77:]
            row: dict = {"op": line[0], "text": shown_text, "file": name[:120]}
            if line[0] == "+":
                risks = line_risks(text)
                for words, _mark, blocks in risks:
                    say(words)
                    blocked = blocked or blocks
                marks = list(dict.fromkeys(mark for _w, mark, _b in risks))
                if marks:
                    row["risk"] = ", ".join(marks)[:60]
            if row["text"].strip():
                lines.append(row)
    if not shown:
        return None
    picked = _pick_lines(lines)
    return {
        "files": shown,
        "findings": found[:MAX_FINDINGS],
        "more": max(0, len(found) - MAX_FINDINGS),
        "lines": picked,
        "lines_more": len(lines) - len(picked),
        "safe": not blocked,
    }


def _whole_texts(read, gh: str, repo: str, head: str, files: list) -> dict:
    """{workflow name: its text at the commit `head`} for the changed workflows (at most MAX_WHOLE); a file
    GitHub does not give is left out, so the change is not labelled safe."""
    out: dict = {}
    names = [
        f.get("filename")
        for f in files
        if isinstance(f, dict) and is_workflow(f.get("filename")) and f.get("status") != "removed"
    ]
    if len(names) > MAX_WHOLE or len(files) >= COMPARE_MAX:
        return out
    for name in names:
        if not SAFE_NAME.fullmatch(str(name)):
            continue  # not read, so not safe
        path = f"repos/{repo}/contents/{name}?ref={head}"
        r = read(gh, ["api", path, "-H", "Accept: application/vnd.github.raw"], 20)
        if r.returncode == 0:
            out[name] = r.stdout
    return out


COMPARE_MAX = (
    300  # GitHub's compare lists no more files than this: a workflow file may be missing from a full list
)

FILES_MOST = 3000  # GitHub's list of a pull request's files ends here: with this many, some may be left out
UNSEEN_FILES = "GitHub did not list every changed file, so a CI workflow could be among them"


def _all_files(read, gh: str, url: str, head: str, base: str, listed: list) -> list | None:
    """Every file the pull request changes at `head` against `base`, as GitHub lists them (compare ends at
    COMPARE_MAX with `listed`); None when the list could not be read whole for that commit and base, misses a
    listed file, or leaves out a renamed file's old name."""
    repo, num = _parts(url)
    jq = ".[] | {filename, previous_filename, status, additions, deletions, patch} | @json"
    try:
        r = read(gh, ["api", "--paginate", f"repos/{repo}/pulls/{num}/files?per_page=100", "--jq", jq], 60)
        rows = r.stdout.split("\n") if r.returncode == 0 else []  # a patch may hold other line breaks
        files = [json.loads(line) for line in rows if line.strip()]
        if not files or len(files) >= FILES_MOST:
            return None
        if any(f.get("status") == "renamed" and not f.get("previous_filename") for f in files):
            return None
        v = read(gh, ["pr", "view", url, "--json", "headRefOid,baseRefName,changedFiles"], 15)
        now = json.loads(v.stdout) if v.returncode == 0 else {}
        names = {f["filename"] for f in files}
        same = (now.get("headRefOid"), now.get("baseRefName"), now.get("changedFiles")) == (
            head,
            base,
            len(names),
        )
        return files if same and all(f["filename"] in names for f in listed) else None
    except GitHubUnreachable:
        raise
    except (Refused, ValueError, AttributeError, KeyError, TypeError):  # no answer in time, or not a list
        return None


def workflow_check(url: str, head: str, own: bool = False, must_read: bool = False) -> dict | None:
    """check_workflows() for exactly the commit `head` of the pull request at `url` (GitHub's compare of its
    base branch with that commit, and each changed workflow read whole at that commit), read-only with
    whatever login this process has (own: the person's own gh login, with no helper token, as on a Merge
    click). More files than compare lists: the pull request's own whole list counts (ORCH-6186), and one that
    cannot be read whole counts as a workflow change. None when it changes no CI workflow or GitHub cannot be
    read; must_read (ORCH-4722, a card nobody looks at while it is made): GitHubUnreachable when it cannot be
    read, so None only says "no workflow"."""

    def unread() -> None:
        if must_read:
            raise GitHubUnreachable(UNREACHABLE)

    gh = shutil.which("gh")
    if gh is None or not is_pr_url(url) or not SHA.fullmatch(str(head or "")):
        return unread()
    repo, _ = _parts(url)
    try:
        read = (lambda *a: _answered(_gh(*a))) if own else _gh_plain  # own: a Merge click retries
        v = read(gh, ["pr", "view", url, "--json", "baseRefName"], 15)
        base = (json.loads(v.stdout) if v.returncode == 0 else {}).get("baseRefName")
        if not isinstance(base, str) or not base:
            return unread()
        c = read(gh, ["api", f"repos/{repo}/compare/{base}...{head}", "--jq", ".files"], 30)
        files = json.loads(c.stdout) if c.returncode == 0 else None
        if not isinstance(files, list):
            return unread()
        if len(files) >= COMPARE_MAX:
            whole_list = _all_files(read, gh, url, head, base, files)
            if whole_list is None and must_read:
                return unread()
            if whole_list is None:
                seen = check_workflows(files) or {"files": [], "more": 0, "lines": [], "lines_more": 0}
                found = [UNSEEN_FILES, *(seen.get("findings") or [])][:MAX_FINDINGS]
                return {**seen, "findings": found, "safe": False}
            files = whole_list
        if not any(
            isinstance(f, dict) and (_is_ci(f.get("filename")) or _is_ci(f.get("previous_filename")))
            for f in files
        ):
            return None
        whole = _whole_texts(read, gh, repo, head, files)
    except GitHubUnreachable:
        if own or must_read:  # ORCH-1415: a blip here would skip the review and make the merge look refused
            raise
        return None
    except (Refused, ValueError, AttributeError):
        return unread()
    return check_workflows(files, whole)


def workflow_words(wf: dict) -> str:
    """The one line a card shows for check_workflows()'s answer."""
    found = list(wf.get("findings") or [])
    if wf.get("more"):
        found.append(f"and {wf['more']} more")
    if wf.get("safe"):
        return SAFE_WORDS
    if not found:
        return (
            "Workflow check: no new secrets, tokens, permissions, outside actions, risky triggers or "
            "downloads run in a shell in added lines."
        )
    return "Workflow check, look at this: " + "; ".join(found) + "."


RELEASE_PREFIX = "release/"
RELEASE_FROM = "develop"  # a release only carries what is on this branch already (reviewed there)
# the branch the release keeper opens every release into (releasekeeper: --base main). Not the repository's
# default branch: in orch that is develop, so a release into main never counted as one (ORCH-178).
RELEASE_INTO = "main"


def release_problem(url: str, head: str) -> str | None:
    """Why a pull request is not a release that may merge without a click (None = it is one): it must
    come from a release/... branch into main (RELEASE_INTO), and change nothing that is not on
    develop already (GitHub's compare develop...<commit> lists no file). Read-only, with any login."""
    repo, _ = _parts(url)
    gh = shutil.which("gh")
    if gh is None or not SHA.fullmatch(str(head or "")):
        return "GitHub could not be read"
    try:
        v = _gh_plain(gh, ["pr", "view", url, "--json", "baseRefName,headRefName,isCrossRepository"], 15)
        pr = json.loads(v.stdout) if v.returncode == 0 else None
        # the branch's own commit (a tag of that name cannot stand in), then compare commit to commit
        b = _gh_plain(gh, ["api", f"repos/{repo}/branches/{RELEASE_FROM}", "--jq", ".commit.sha"], 15)
        base = b.stdout.strip() if b.returncode == 0 else ""
        if not SHA.fullmatch(base):
            return "GitHub could not be read"
        c = _gh_plain(gh, ["api", f"repos/{repo}/compare/{base}...{head}", "--jq", ".files | length"], 20)
    except (Refused, ValueError):
        return "GitHub could not be read"
    if not isinstance(pr, dict) or v.returncode != 0:
        return "GitHub could not be read"
    if pr.get("isCrossRepository") is not False:
        return "it comes from another repository"
    if not str(pr.get("headRefName") or "").startswith(RELEASE_PREFIX):
        return f"it does not come from a {RELEASE_PREFIX}... branch"
    if pr.get("baseRefName") != RELEASE_INTO:
        return f"it does not go into {RELEASE_INTO}"
    if c.returncode != 0 or c.stdout.strip() != "0":
        return f"it changes files that are not on {RELEASE_FROM}"
    return None


# ORCH-6405: a Merge click adds the person's review only when the card said so. These words on the card are
# the permission: card_says_review() is what review asks before it lets merge() add a review.
APPROVE_WORDS = "Your click also approves this exact version on GitHub."
CI_WHY = (
    "It changes a CI workflow, so GitHub waits for you to approve it: your click approves "
    "this exact version and merges it with your own GitHub login."
)
RELEASE_WHY = " When you allowed it in Settings, it merges by itself once every check is green."
CODEOWNERS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")  # GitHub reads the first of these


def card_says_review(card) -> bool:
    """True when this merge card tells the person that their click approves the change."""
    if not isinstance(card, dict):
        return False
    pv = card.get("preview")
    paras = pv.get("paras") if isinstance(pv, dict) else None
    # exactly where and as orch writes them: a text that only contains or continues them does not count
    first = isinstance(paras, list) and paras[:1] == [APPROVE_WORDS]
    return first or card.get("why") in (CI_WHY, CI_WHY + RELEASE_WHY)


def _owned(pattern: str) -> re.Pattern:
    """One CODEOWNERS path pattern as a regex. Generous on purpose: a card that names a review GitHub
    then does not want costs nothing, a missed one makes the click fail."""
    body = pattern.rstrip("/")
    anchored = "/" in body
    parts = re.split(r"(\*\*/|\*\*|\*|\?)", body.lstrip("/"))
    wild = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    rx = "".join(wild.get(x) or re.escape(x) for x in parts)
    tail = "/.*" if pattern.endswith("/") else "(?:/.*)?"
    return re.compile(("" if anchored else "(?:.*/)?") + rx + tail)


def owned_by_someone(codeowners: str, names: list[str]) -> bool:
    """True when a line of this CODEOWNERS text that names an owner matches one of the files."""
    for line in codeowners.splitlines():
        words = line.split("#", 1)[0].split()
        if len(words) > 1 and any(_owned(words[0]).fullmatch(n) for n in names):
            return True
    return False


def review_wanted(url: str, head: str) -> bool:
    """Whether GitHub may want the person's review for this pull request, so its Merge card has to say
    that the click gives it: GitHub says a review is required, or a changed file is one the base branch's
    CODEOWNERS names (a rule set asks for that review without saying so). CI files are not asked here
    (workflow_check). Read-only. Anything that cannot be read counts as yes."""
    repo, num = _parts(url)
    gh = shutil.which("gh")
    if gh is None or not SHA.fullmatch(str(head or "")):
        return True
    try:
        v = _gh_plain(gh, ["pr", "view", url, "--json", "reviewDecision,baseRefName"], 15)
        pr = json.loads(v.stdout) if v.returncode == 0 else {}
        base = pr.get("baseRefName")
        if pr.get("reviewDecision") == "REVIEW_REQUIRED" or not SAFE_NAME.fullmatch(str(base or "")):
            return True
        for path in CODEOWNERS:
            got = _gh_plain(
                gh,
                [
                    "api",
                    f"repos/{repo}/contents/{path}?ref={base}",
                    "-H",
                    "Accept: application/vnd.github.raw",
                ],
                20,
            )
            if got.returncode == 0:
                break
            if "Not Found" not in f"{got.stderr}{got.stdout}":
                return True
        else:
            return False  # no CODEOWNERS: no file has an owner
        jq = ".[] | {filename, previous_filename} | @json"
        r = _gh_plain(
            gh, ["api", "--paginate", f"repos/{repo}/pulls/{num}/files?per_page=100", "--jq", jq], 60
        )
        rows = [json.loads(x) for x in r.stdout.split("\n") if x.strip()] if r.returncode == 0 else []
        names = [n for f in rows for n in (f.get("filename"), f.get("previous_filename")) if n]
        if not names or len(rows) >= FILES_MOST:
            return True
        return owned_by_someone(got.stdout, names)
    except (Refused, ValueError, AttributeError):
        return True


def head_of(url: str) -> str:
    """The newest commit of an open pull request, read when the card is made: the click merges exactly it."""
    _parts(url)
    gh = shutil.which("gh")
    if gh is None:
        raise Refused("--merge needs the GitHub command line (gh) to read the pull request.")
    state, _, head, _, _ = _view(gh, url, env_own=False)
    if state != "OPEN":
        raise Refused("That pull request is not open on GitHub, so there is nothing to merge.")
    return head


def _unfinished_checks(gh: str, url: str, excused: frozenset = frozenset(), head: str = "") -> str | None:
    """Plain words when the pull request's checks have not all passed yet ("3 of 18 checks still running",
    "1 check failed: lint"), read now at GitHub; None when they passed, there are none (a repository without
    checks), or GitHub could not be read (GitHub's own rules then decide). `excused`: (full check name,
    conclusion) pairs that may be red (a release's named exceptions, ORCH-178); every other check must pass,
    none may still run, and GitHub must answer: with exceptions nothing merges on an unread or empty list.
    The quarantine workflow's checks on `head` do not count (without_quarantine, ORCH-2399)."""
    unread = "GitHub could not be read right before the merge" if excused else None
    try:
        v = _answered(_gh(gh, ["pr", "view", url, "--json", "statusCheckRollup"], 15))
        rollup = (json.loads(v.stdout) if v.returncode == 0 else {}).get("statusCheckRollup")
        rollup = without_quarantine(rollup, _parts(url)[0], head, lambda a, t: _answered(_gh(gh, a, t)))
    except GitHubUnreachable:
        raise
    except (ValueError, AttributeError, Refused):
        return unread
    if not isinstance(rollup, list) or not rollup:
        return unread
    if excused and failed_names(rollup) is None:  # still running, or a list it cannot judge
        return checks_state(rollup)[1] if all(isinstance(c, dict) for c in rollup) else unread
    tone, words = checks_state(rollup)
    if tone == "failed" and excused and set(failed_names(rollup) or [("", "")]) <= excused:
        return None
    return None if tone == "done" else words


def merge(
    url: str,
    head: str,
    add_review: bool = False,
    excused: frozenset = frozenset(),
    retry_for: int | None = None,
    wait_for=None,
) -> dict:
    """Merge the pull request at `url` as the person signed in to gh, only while its newest commit is still
    `head` (what the card showed). Returns {"login", "already"}: already is True when it was merged before (a
    second click, or a retry after a crash), which is not an error. add_review True only for a card that
    said the click approves (card_says_review, ORCH-6405); else, and for `orch ref merge`, the person's
    review is never added: where the branch rules want one, GitHub refuses and says so. excused:
    (check name, conclusion) pairs that may be red (only the release keeper's named exceptions, ORCH-178).
    ORCH-1415: while GitHub gives no answer the whole merge is tried again from the start; new tries start
    for RETRY_FOR seconds (retry_for: other seconds, a phone answer). A try that merged before its answer got
    lost then reads MERGED: already. Still no answer: GitHubUnreachable (the card stays open), never
    MergeFailed (that sends the card back). The same for BaseMoved, another merge in the same seconds
    (ORCH-6718): each try reads the commit and its checks again, so only what the person saw is merged.
    wait_for() (ORCH-6770) is asked once everything here says yes, right before the merge: a line means the
    merge queue took the click and merges this commit itself; nothing is merged here, `waits` is the line."""
    end, n = time.monotonic() + (RETRY_FOR if retry_for is None else retry_for), 0
    while True:
        try:
            return _merge_once(url, head, add_review, excused, wait_for)
        except (GitHubUnreachable, BaseMoved) as e:
            wait = RETRY_WAITS[min(n, len(RETRY_WAITS) - 1)]
            if time.monotonic() + wait > end:
                if isinstance(e, BaseMoved):
                    raise
                raise GitHubUnreachable(UNREACHABLE) from None
            if isinstance(e, BaseMoved) and e.reviewed:
                add_review = False  # it is on this commit already: not a second time
            time.sleep(wait)
            n += 1


def _login_of(gh: str, repo: str) -> str:
    """The login of the person's gh sign-in that the calls about `repo` use."""
    who = _answered(_gh(gh, ["api", "user", "--jq", ".login"], 15, about=repo))
    login = who.stdout.strip()
    if who.returncode != 0 or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
        raise Refused(NO_GH)
    return login


@contextlib.contextmanager
def _turn():
    """Merges of this computer one after another (three Merge cards pressed in a row, ORCH-6718). Only to meet
    less often: without the lock (busy for TURN_WAIT, no orch home) the merge goes on; merge() tries again."""
    from orch import addons, procs

    with contextlib.ExitStack() as stack:
        with contextlib.suppress(OSError, Refused):
            stack.enter_context(procs.file_lock(addons.home() / "github-merge.lock", wait=TURN_WAIT))
        yield


def _policy_refused(done) -> bool:
    """gh did not merge because of the branch rules (a missing review reads like this, without its name)."""
    return done.returncode != 0 and "base branch policy prohibits" in f"{done.stderr}{done.stdout}"


def _merge_once(url: str, head: str, add_review: bool, excused: frozenset, wait_for=None) -> dict:
    """One try of merge(); GitHubUnreachable when GitHub gave no answer at any step."""
    repo, num = _parts(url)
    if not isinstance(head, str) or not SHA.fullmatch(head):
        raise Refused("This merge card has no commit to merge. Ask the helper for a new card.")
    gh = shutil.which("gh")
    if gh is None:
        raise Refused(NO_GH)
    owner = repo.split("/")[0].lower()
    saved = remembered(owner)
    login = _login_of(gh, repo)
    state, review, now, author, base = _view(gh, url, env_own=True)
    if remembered(owner) != saved:  # ORCH-3958: reading it found another of the person's gh logins
        login = _login_of(gh, repo)
    if state == "MERGED":
        return {"login": login, "already": True}
    if state != "OPEN":
        raise Refused("The pull request is closed on GitHub, so it cannot be merged. Open it to see why.")
    if now != head:
        raise MergeFailed(CHANGED)
    unfinished = _unfinished_checks(gh, url, frozenset(excused), head)
    if unfinished:  # say it plainly instead of GitHub's "base branch policy prohibits the merge"
        raise Refused(
            f"Its checks have not all passed yet ({unfinished}), so nothing was merged. "
            "The card stays: click Merge again when they are green."
        )
    # The branch rules want a review: the click is the person's, on THIS commit. A rule set (not the classic
    # branch protection) asks for the code owner's review without GitHub saying REVIEW_REQUIRED: the decision
    # comes back empty, so a CI workflow change (ORCH-305: always the code owner's) is approved as well
    # (ORCH-314: the owner's click on #1343 failed with "the base branch policy prohibits the merge").
    reviewed, refused = False, ""

    def approve() -> str:
        """Add the person's review on this commit; GitHub's reason when it did not take it."""
        if author.lower() == login.lower():  # GitHub refuses an author's own review (ORCH-1118)
            diag.log("ghmerge.own_pull_request", "info", repo=repo, number=num)
            raise OwnPullRequest(OWN_PR, base)
        got = _answered(_gh(
            gh,
            ["api", "-X", "POST", f"repos/{repo}/pulls/{num}/reviews", "-f", f"commit_id={head}",
             "-f", "event=APPROVE", "-f", f"body={REVIEW_BODY}"],
            15,
        ))  # fmt: skip
        if got.returncode == 0:
            return ""
        # #1764: else the person only sees "base branch policy prohibits the merge"
        diag.log("ghmerge.review_failed", "warn", repo=repo, number=num, rc=got.returncode)
        return _first_line(got.stderr or got.stdout) or "no reason given"

    def merge_now():
        """(gh's answer, True when it is merged already: an earlier try landed, GitHub only showed it late)"""
        with _turn():
            out = _answered(_gh(gh, ["pr", "merge", url, "--merge", "--match-head-commit", head], 25))
        return out, out.returncode != 0 and _view(gh, url, env_own=True)[0] == "MERGED"

    if add_review and (
        review == "REVIEW_REQUIRED" or (review == "" and workflow_check(url, head, own=True) is not None)
    ):
        reviewed, refused = True, approve()
    waits = wait_for() if wait_for is not None and not refused else ""
    if waits and add_review and not reviewed and author.lower() != login.lower():
        # GitHub may want it for any file CODEOWNERS names (ORCH-5187); the queue cannot add theirs
        reviewed, refused = True, approve()
    if waits and not refused:
        return {"login": login, "already": False, "waits": waits}
    done, landed = merge_now()
    # ORCH-5187: the code owner's review can be wanted for any file CODEOWNERS names (#6947 changed only that
    # list), and only GitHub's refusal says so: the click's review is added then, and the merge tried again.
    if add_review and review == "" and not reviewed and not landed and _policy_refused(done):
        reviewed, refused = True, approve()
        if not refused:
            done, landed = merge_now()
    if landed:
        return {"login": login, "already": True}
    if done.returncode != 0 and BASE_MOVED.search(f"{done.stderr}\n{done.stdout}"):
        raise BaseMoved(
            f"GitHub did not merge it: {_first_line(done.stderr or done.stdout)}. {OPEN_IT}",
            reviewed=reviewed and not refused,
        )
    if done.returncode != 0 and refused:
        raise MergeFailed(
            f"GitHub did not add your review ({refused}), so it did not merge it: "
            f"{_first_line(done.stderr or done.stdout)}. {OPEN_IT}"
        )
    if done.returncode != 0:
        raise MergeFailed(f"GitHub did not merge it: {_first_line(done.stderr or done.stdout)}. {OPEN_IT}")
    ghlimit.count("merge", url)  # the person's own click never waits, but it uses up the hour too
    return {"login": login, "already": False}
