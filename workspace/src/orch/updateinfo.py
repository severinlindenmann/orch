"""What the update page and `orch update` say about versions: the installed release, the newest one and a
short plain list of what changed. Best effort and read-only: a network or git problem gives "unknown",
never an error.

A release is a merge of a `release/part<N>` pull request: the number N is what a person reads ("orch 16").
The install records the number next to its commit (installed.json); the newest one is read from the install
source (GitHub API, or the git folder of a local source).

The record is written at the end of an update and can be stale or missing. A source zip from GitHub names
its own commit (built.txt), and that names the code that runs before the record does."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from orch import addons, updatenotes
from orch.services import _printable

RELEASE_MERGE = re.compile(
    r"^Merge pull request #\d+ from \S*?/?release/part(\d+)(?:\.(\d+))?", re.MULTILINE
)  # part33 = release 33, part33.1 = its first fix release (ORCH-552)
VERSION_RE = re.compile(r"[1-9][0-9]{0,5}(?:\.[1-9][0-9]{0,3})?")
PR_MERGE = re.compile(r"^Merge pull request #\d+ from \S+\n+(?P<title>[^\n]+)")
# One member of a merge queue group; its title stands below the first line (ORCH-6674; older ones carry none).
TAKE_IN = re.compile(r"^Merge queue: take in #\d+(?:\n+(?P<title>[^\n]+))?")
# A release titled only with what it was cut from ("Develop 0123d34a -> main") tells a person nothing.
CUT_FROM = re.compile(r"\S+ [0-9a-f]{7,40} -> \S+", re.IGNORECASE)
PREFIX = re.compile(r"^[A-Za-z][\w /()-]{0,24}:\s+")
# issue and ticket numbers ("#1393", "ORCH-411"), with a "closes" or "fixes" before them
REFS = re.compile(
    r"(?:\b(?i:closes|fixes|fixed|resolves|refs?|see)\s+)?(?:\b[A-Z][A-Z0-9]{1,9}-\d+\b|#\d+\b)"
)
MAX_LINES = 5
# How old the update answer may be. It is kept for every workspace and command of this computer in one file
# (ghlook, ORCH-3044): several dashboards each asking every 10 minutes used up GitHub's 60 calls an hour.
LOOK_EVERY = 24 * 3600  # a release install asks GitHub about once a day
BRANCH_LOOK_EVERY = 900  # a development build follows its branch closely (the demo on the newest develop)
RETRY_FAILED = 3600  # the last look failed (no network, GitHub's limit): look again after an hour
AGAIN_EVERY = 300  # Check again asks GitHub at most every five minutes for the whole computer
SHARED = "orch"  # the update answer's name in the shared file

_lock = threading.Lock()


def version(n: int, fix: int | None = None) -> int | str:
    """A release as a person reads it: 33, or "33.1" for the first fix release of 33."""
    return f"{n}.{fix}" if fix else n


def as_version(v, stored: bool = False) -> int | str | None:
    """33, "33" or "33.1" as a release value (33 or "33.1"); anything else None. stored: as written to a
    file, where a plain release is a number and only a fix release is text ("9" there is no release)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 0 < v < 10**6 else None
    if isinstance(v, str) and VERSION_RE.fullmatch(v) and not (stored and "." not in v):
        n, _, fix = v.partition(".")
        return version(int(n), int(fix) if fix else None)
    return None


def vkey(v) -> tuple[int, int]:
    """Order of releases: 33 < 33.1 < 33.2 < 34. Unknown values sort first."""
    v = as_version(v)
    if v is None:
        return (0, 0)
    n, _, fix = str(v).partition(".")
    return (int(n), int(fix or 0))


def release_in(messages: list[str]) -> int | str | None:
    """The release of the newest release merge in these commit messages (newest first): 33 or "33.1"."""
    for m in messages:
        hit = RELEASE_MERGE.match(m or "")
        if hit:
            return version(int(hit[1]), int(hit[2]) if hit[2] else None)
    return None


def _plain(title: str) -> str:
    """A pull request title as a line for people: no type prefix, no issue or ticket numbers ("#1393",
    "(ORCH-411)"); empty when nothing but numbers is left (report r-1118-0907: Home showed "#1393, #1381")."""
    t = _printable(title).strip()
    t = PREFIX.sub("", t, count=1).strip()
    t = REFS.sub("", t)
    t = re.sub(r"\(\s*[,;/]?\s*\)|\[\s*\]", "", t)
    t = re.sub(r"\s+([,.;:)])", r"\1", re.sub(r"\s{2,}", " ", t)).strip(" ,;:/-–—").rstrip(".").strip()
    if not re.search(r"[A-Za-z]{2}", t):
        return ""
    return (t[:1].upper() + t[1:])[:100]


def _pr_titles(messages: list[str]) -> list[str]:
    """The plain titles of the merged pull requests in these commit messages, each once."""
    titles = []
    for m in messages:
        hit = PR_MERGE.match(m or "") or TAKE_IN.match(m or "")
        if not hit or RELEASE_MERGE.match(m):
            continue
        t = _plain(hit["title"] or "")
        if t and t not in titles:
            titles.append(t)
    return titles


def _waiting(messages: list[str]) -> int:
    """The changes these commit messages hold: those with a title, and the queue's members without one."""
    bare = sum(1 for m in messages if (hit := TAKE_IN.match(m or "")) and not _plain(hit["title"] or ""))
    return len(_pr_titles(messages)) + bare


def changes_from(messages: list[str]) -> list[str]:
    """Plain lines (newest first) from the merged pull requests in these commit messages (newest first):
    the first MAX_LINES titles, then 'and N more'. Release merges are not a change of their own."""
    titles = _pr_titles(messages)
    if len(titles) < MAX_LINES:  # the release titles are the release notes: they follow the pull requests
        for m in messages:
            hit = PR_MERGE.match(m or "")
            t = (
                _plain(re.sub(r"^Release \d+(?:\.\d+)?:\s*", "", hit["title"]))
                if hit and RELEASE_MERGE.match(m)
                else ""
            )
            if t and t not in titles and not CUT_FROM.fullmatch(t):
                titles.append(t)
    out = titles[:MAX_LINES]
    if len(titles) > MAX_LINES:
        out.append(f"and {len(titles) - MAX_LINES} more")
    return out


def _local_messages(kind: str, a: str, b: str | None) -> list[str] | None:
    from orch import safegit

    folder = addons.file_repo(addons.repo()) or Path(addons.repo())
    # 'at' follows the main line (release merges); 'between' sees every merged pull request in the range
    args = ["log", *(["--first-parent"] if kind == "at" else []), "-n", "100" if kind == "at" else "250"]
    args.append("--format=%B%x00")
    args.append(a if kind == "at" else f"{a}..{b}")
    rc, out, _ = safegit.run(args, folder, 10, read_only=True, filters=True, root=folder)
    return [m.strip() for m in out.split("\x00") if m.strip()] if rc == 0 else None


def _github_messages(kind: str, a: str, b: str | None) -> list[str] | None:
    from urllib.parse import quote

    from orch import ghlook

    api = addons._github_api()
    if not api:
        return None
    if kind == "at":
        url = f"{api}/commits?sha={quote(a, safe='')}&per_page=100"
    else:
        url = f"{api}/compare/{a}...{b}"
    data = ghlook.api_json(url)
    rows = data if kind == "at" else data.get("commits")
    if not isinstance(rows, list):
        return None
    msgs = [
        r["commit"]["message"]
        for r in rows
        if isinstance(r, dict)
        and isinstance(r.get("commit"), dict)
        and isinstance(r["commit"].get("message"), str)
    ]
    return msgs if kind == "at" else msgs[::-1]  # the compare list is oldest first; ours is newest first


def _fetch_messages(kind: str, a: str, b: str | None = None) -> list[str] | None:
    """Commit messages, newest first. kind 'at': the history up to commit/ref `a`; 'between': a..b."""
    try:
        if addons._is_local(addons.repo()) or addons.file_repo(addons.repo()) is not None:
            return _local_messages(kind, a, b)
        return _github_messages_kept(kind, a, b)
    except Exception:  # noqa: BLE001 - best effort: no network, rate limit, odd answer
        return None


def _github_messages_kept(kind: str, a: str, b: str | None) -> list[str] | None:
    """The history of a commit and the changes between two commits never change: kept by commit in the
    shared file, so a look that finds the same newest commit asks GitHub only for that commit."""
    from orch import ghlook

    fixed = addons._sha_or_none(a) and (kind == "at" or addons._sha_or_none(b))
    key = f"{kind}:{addons.repo()}:{a}:{b or ''}"
    if fixed:
        got = ghlook.fixed_get(key)
        if isinstance(got, list) and all(isinstance(m, str) for m in got):
            return got
    msgs = _github_messages(kind, a, b)
    if fixed and msgs is not None:
        ghlook.fixed_put(key, msgs)
    return msgs


RELEASE_BRANCH = re.compile(r"^release/part(\d+)(?:\.(\d+))?(?:-|$)")


def _github_release_line() -> list[tuple[int | str, str]] | None:
    from orch import ghlook

    api = addons._github_api()
    if not api:
        return None
    url = f"{api}/pulls?state=closed&base={addons.RELEASE_REF}&sort=updated&direction=desc&per_page=100"
    rows = ghlook.api_json(url, timeout=8)
    if not isinstance(rows, list):
        return None
    out = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("merged_at"):
            continue
        head = row.get("head") if isinstance(row.get("head"), dict) else {}
        hit = RELEASE_BRANCH.match(head.get("ref") or "")
        sha = addons._sha_or_none(row.get("merge_commit_sha"))
        if hit and sha:
            out.append((version(int(hit[1]), int(hit[2]) if hit[2] else None), sha))
    return out


def _git_release_line(folder: Path) -> list[tuple[int | str, str]] | None:
    from orch import safegit

    args = ["log", "--first-parent", "-n", "400", "--format=%H%x01%B%x00", addons.RELEASE_REF]
    rc, out, _ = safegit.run(args, folder, 10, read_only=True, filters=True, root=folder)
    if rc != 0:
        return None
    line = []
    for chunk in out.split("\x00"):
        sha, _, msg = chunk.strip().partition("\x01")
        hit = RELEASE_MERGE.match(msg)
        if hit and addons._sha_or_none(sha):
            line.append((version(int(hit[1]), int(hit[2]) if hit[2] else None), sha.strip()))
    return line


def release_line() -> list[tuple[int | str, str]] | None:
    """The releases of the install source's release branch as (release, merge commit), newest first (33.1
    after 33), one entry per release; None when they cannot be read (no network, unknown host)."""
    try:
        r = addons.repo()
        if addons.file_repo(r) is not None:
            got = _git_release_line(addons.file_repo(r))
        elif addons._is_local(r):
            got = _git_release_line(Path(r))
        else:
            got = _github_release_line()
    except Exception:  # noqa: BLE001 - best effort: no network, rate limit, odd answer
        return None
    if got is None:
        return None
    seen: dict = {}
    for n, sha in got:
        seen.setdefault(n, sha)  # the newest merge of a number wins (a release merged twice)
    return sorted(seen.items(), key=lambda x: vkey(x[0]), reverse=True)


# Filled in by `git archive` (.gitattributes export-subst): the commit and its subject line. A git or folder
# install and a checkout keep the placeholders, which are no commit.
BUILT = Path(__file__).with_name("built.txt")


def built() -> dict:
    """{"sha", "release"} the installed code says about itself (None for what it does not say)."""
    try:
        lines = BUILT.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        lines = []
    sha = addons._sha_or_none(lines[0]) if lines else None
    return {"sha": sha, "release": release_in(lines[1:2]) if sha else None}


def recorded() -> dict:
    """{"sha", "release"} as the last finished update wrote them (installed.json)."""
    try:
        d = json.loads((addons.home() / "installed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = None
    d = d if isinstance(d, dict) else {}
    return {"sha": addons._sha_or_none(d.get("sha")), "release": as_version(d.get("release"), stored=True)}


def unfinished() -> bool:
    """New code is installed, but its update never got as far as recording it (its project step failed or
    was killed, or an add-on install brought newer code): the update is still to be run."""
    own, got = built()["sha"], recorded()["sha"]
    return bool(own and got and own != got)


def installed() -> dict:
    """{"sha", "release"} of this install (None for what is not known): what the code says about itself,
    else the record."""
    got = recorded()
    own = built()
    if own["sha"] is None:
        return got
    # a release recorded for another commit says nothing about this one
    kept = got["release"] if got["sha"] == own["sha"] else None
    return {"sha": own["sha"], "release": own["release"] or kept}


def installed_since(at: float) -> bool:
    """An install ran at or after `at` but GitHub did not tell its commit: installed.json holds no sha, only
    the `pending` ref and start time (addons._pending_install). The update worked; its commit is looked up
    later (ORCH-3308)."""
    try:
        d = json.loads((addons.home() / "installed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(d, dict):
        return False
    p = d.get("pending")
    if addons._sha_or_none(d.get("sha")) or not isinstance(p, dict):
        return False
    t = p.get("at")
    return isinstance(t, int) and not isinstance(t, bool) and t >= int(at)


def label(release: int | str | None, sha: str | None, ref: str) -> str:
    if release:
        return f"orch {release}"
    if sha:
        if sha.startswith(ref.lower()):  # installed from a commit: name it once
            return f"orch {sha[:8]}"
        return f"orch {_printable(ref)} {sha[:8]}"
    return f"orch {addons._orch_version()}"


def origin_sha() -> str | None:
    """The commit this orch was installed from when the install itself tells it (no network): the commit uv
    recorded for a git install, or a ref that is a commit (ORCH_REF=9c4ba8a2). None for a branch zip."""
    try:
        sha = addons._origin_commit()
        if sha:
            return sha
        r = addons.ref()
    except Exception:  # noqa: BLE001
        return None
    return r.lower() if _COMMIT_REF.fullmatch(r) else None


_COMMIT_REF = re.compile(r"[0-9a-fA-F]{7,40}")


def current_label(with_build: bool = True) -> str:
    """What `orch --version` and `orch status` print. A fresh install whose commit was not recorded (the
    install could not ask the source) still names its commit when the install tells it (ORCH-632).
    with_build=False leaves out the build words (`orch --version` shows the build on its own line)."""
    try:
        got = installed()
        sha = got["sha"] or (None if got["release"] else origin_sha())
        text = label(got["release"], sha, addons.ref())
    except Exception:  # noqa: BLE001
        text = f"orch {addons._orch_version()}"
    return text + build_words() if with_build else text


def version_text() -> str:
    """`orch --version`: the release, then the build and the install kind on their own lines. They are two
    things: switching to the development build changes what runs, never how orch was installed (ORCH-1795)."""
    from orch import home as orch_home

    try:
        build = "release" if addons.build() == "release" else "development"
    except Exception:  # noqa: BLE001
        build = "unknown"
    return f"{current_label(with_build=False)}\nBuild: {build}\nInstall kind: {orch_home.install_kind()}"


def build_words() -> str:
    """' (development build)' when this orch is not a release, so nobody mistakes one for the other."""
    try:
        return "" if addons.build() == "release" else " (development build)"
    except Exception:  # noqa: BLE001
        return ""


def release_now(sha: str | None) -> int | str | None:
    """The release the install source has at this commit (read from its history): 33 or "33.1"."""
    if not sha:
        return None
    own = built()
    if own["sha"] == sha and own["release"]:
        return own["release"]  # no network: the installed code says it
    msgs = _fetch_messages("at", sha)
    return release_in(msgs) if msgs else None


def _compute_held(held: dict, have: dict) -> dict:
    """Held at a release it went back to: an update is offered only once a release newer than the one left
    is out (that update leaves the hold and takes the release branch again)."""
    out = {
        "installed": {**have, "label": label(have["release"] or held["release"], have["sha"], "main")},
        "newest": None,
        "update_available": False,
        "changes": [],
        "held": {"release": held["release"], "left": held["left"]},
    }
    line = release_line()
    if not line:
        return out
    n, sha = line[0]
    out["newest"] = {"sha": sha, "release": n, "label": label(n, sha, "main")}
    if vkey(n) > vkey(held["left"]):
        out["update_available"] = True
        if have["sha"]:
            out["changes"] = updatenotes.coming(sha) + changes_from(
                _fetch_messages("between", have["sha"], sha) or []
            )
    return out


def _commit_at(ref: str, at: int) -> str | None:
    """The commit `ref` pointed at, at time `at` (Unix seconds), from the GitHub API; None when unknown."""
    from urllib.parse import quote

    from orch import ghlook

    api = addons._github_api()
    if not api:
        return None
    until = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
    url = f"{api}/commits?sha={quote(ref, safe='')}&until={until}&per_page=1"
    try:
        rows = ghlook.api_json(url)
    except Exception:  # noqa: BLE001 - best effort: still no answer, try again next time
        return None
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return addons._sha_or_none(rows[0].get("sha"))
    return None


def _resolve_release(sha: str) -> None:
    """The install source told the commit of an update but not its history, so the commit was saved without
    its release number: look the number up now (a commit's history is kept, so this asks GitHub once). No
    answer, or no release in that history (a development build): the record stays as it is."""
    msgs = _fetch_messages("at", sha)
    rel = release_in(msgs) if msgs else None
    if rel is not None:
        addons._save_installed(sha, rel)


def resolve_pending() -> None:
    """An update GitHub did not answer recorded only the ref and time it installed: look up that commit and
    its release number now, and save them (orch then shows the right release again)."""
    try:
        d = json.loads((addons.home() / "installed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(d, dict):
        return
    have = addons._sha_or_none(d.get("sha"))
    if have:
        if as_version(d.get("release"), stored=True) is None:
            _resolve_release(have)
        return
    p = d.get("pending")
    if not isinstance(p, dict):
        return
    ref, at = p.get("ref"), p.get("at")
    if not isinstance(ref, str) or not isinstance(at, int) or isinstance(at, bool):
        return
    sha = _commit_at(ref, at)
    msgs = _fetch_messages("at", sha) if sha else None
    if msgs is not None:  # both answered; else keep `pending` and try again next time
        addons._save_installed(sha, release_in(msgs))


def _compute() -> dict:
    resolve_pending()
    ref = addons.ref()
    have = installed()
    held = addons.pinned()
    if held:
        return _compute_held(held, have)
    newest_sha = addons._source_sha()
    out = {
        "installed": {**have, "label": label(have["release"], have["sha"], ref)},
        "newest": None,
        "update_available": False,
        "changes": [],
    }
    if not newest_sha:
        return out
    history = _fetch_messages("at", newest_sha)
    rel = release_in(history) if history else None
    out["newest"] = {"sha": newest_sha, "release": rel, "label": label(rel, newest_sha, ref)}
    if history is None:  # the newest commit was read, its release number was not: asked again soon
        out["incomplete"] = True
    again = unfinished()
    if have["sha"] and (have["sha"] != newest_sha or again):
        out["update_available"] = True
        msgs = _fetch_messages("between", recorded()["sha"] if again else have["sha"], newest_sha)
        if msgs is None:  # ... and so is a change list that could not be read (ORCH-5608)
            out["incomplete"] = True
        # what to check before updating leads the list (ORCH-4446)
        out["changes"] = updatenotes.coming(newest_sha) + changes_from(msgs or [])
        out["behind"] = _waiting(msgs or [])  # how many changes wait (Home says so when it is many)
    elif not have["sha"]:
        out["update_available"] = None  # unknown: nothing recorded about the installed commit
    return out


def look_every() -> int:
    """How old the shared answer may be: a day for a release install, 15 minutes for a development build."""
    try:
        return LOOK_EVERY if addons.pinned() or addons.ref() == addons.RELEASE_REF else BRANCH_LOOK_EVERY
    except Exception:  # noqa: BLE001
        return LOOK_EVERY


def _key() -> list:
    """What the answer depends on: another source, branch, installed commit or hold asks again."""
    have = installed()
    return [addons.repo(), addons.ref(), have["sha"], have["release"], addons.pinned() or None, unfinished()]


def _fresh(got: dict | None, max_age: float) -> bool:
    from orch import ghlook

    if got is None:
        return False
    value = got.get("value")
    half = isinstance(value, dict) and value.get("incomplete")  # no release number or no change list
    limit = min(max_age, RETRY_FAILED) if ghlook.failed(got) or half else max_age
    return ghlook.age(got) < limit


def info(use_cache: bool = True, max_age: float | None = None) -> dict:
    """The installed and the newest version with what changed, shared by every workspace and command of this
    computer (ghlook). A release install asks its source about once a day, a development build every 15
    minutes. A failed look keeps the last good answer and is tried again after an hour, as is an answer
    without its release number or change list ("incomplete"); while GitHub holds us back nothing is asked.

    use_cache=False asks now and gives only what this look read (the automatic update's own look): when it
    fails, `newest` is None, never the last good answer, so nobody acts on an old one (ORCH-5608)."""
    from orch import ghlook

    if max_age is None:
        max_age = look_every() if use_cache else 0
    key = _key()
    got = ghlook.shared_get(SHARED, key)
    if _fresh(got, max_age):
        return got["value"]
    asked = time.time()
    with _lock, ghlook.looking():
        got = ghlook.shared_get(SHARED, key)
        if (
            got is not None
            and ghlook.age(got) <= time.time() - asked
            and (use_cache or not ghlook.failed(got))
        ):
            return got["value"]  # another process looked while this one waited for it
        value = {**_compute(), "checked_at": int(time.time())}
        good = value.get("newest") is not None
        ghlook.shared_put(
            SHARED, _key(), value, good=good
        )  # the key again: _compute may resolve a pending install
        kept = ghlook.shared_get(SHARED, _key()) if use_cache else None
        if not good and kept is not None and kept.get("good"):
            return kept["value"]  # a failed look shows the last good answer (its checked_at says how old)
        return value


def check_again() -> dict:
    """A person's Check again: asks the source now, at most every five minutes for the whole computer."""
    return info(max_age=AGAIN_EVERY)


def forget() -> None:
    """After an update: the next look asks again."""
    try:
        from orch import ghlook

        ghlook.forget(SHARED)
    except Exception:  # noqa: BLE001
        pass


def _ticket_lines(root, messages: list[str] | None, heading: str) -> list[str]:
    """'<heading>' and one line per ticket of this workspace whose pull request these commits merged."""
    from orch import released

    got = released.tickets_arrived(root, messages or [])
    return [heading, *[f"  - {t}" for t in got]] if got else []


def after_update(
    old_sha: str | None, old_release: int | str | None, new_sha: str | None, root=None
) -> tuple[int | str | None, list[str]]:
    """After an update: the new release number and the lines to print under the update text
    ('Updated orch 15 → 16', then 'What changed:' and the list, then the tickets of this workspace that
    arrived). Nothing when the commit did not change."""
    if not new_sha:
        return None, []
    if old_sha == new_sha:
        return old_release or release_now(new_sha), []
    new_release = release_now(new_sha)
    lines = []
    if old_release and new_release and old_release != new_release:
        lines.append(f"Updated orch {old_release} → {new_release}")
    elif new_release:
        lines.append(f"Updated orch to {new_release}")
    msgs = _fetch_messages("between", old_sha, new_sha) if old_sha else None
    changes = changes_from(msgs or [])
    if changes:
        lines += ["What changed:", *[f"  - {c}" for c in changes]]
    lines += _ticket_lines(root, msgs, "Tickets that arrived:")
    return new_release, lines


def announce_lines(root=None) -> list[str]:
    """What `orch update` says before it waits for the click: 'Updating orch 15 → orch 16', what changed and
    the tickets of this workspace that come with it. Nothing when it is up to date or unknown (best effort,
    never an error)."""
    try:
        data = info()
        if data.get("update_available") is not True:
            return []
        lines = [f"Updating {data['installed']['label']} → {data['newest']['label']}"]
        if data.get("changes"):
            lines += ["What changed:", *[f"  - {c}" for c in data["changes"]]]
        if root is not None:
            msgs = _fetch_messages("between", data["installed"]["sha"], data["newest"]["sha"])
            lines += _ticket_lines(root, msgs, "Tickets that come with it:")
        return lines
    except Exception:  # noqa: BLE001
        return []
