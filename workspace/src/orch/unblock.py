"""The Merge unblocker (`orch github unblock`, ORCH-180): finds green pull requests that do not merge and
merges or reports them, for a repeating automation (no AI call; a pass that finds nothing writes nothing).

The manager stepped in on 17 Nov for three kinds: a merge-on-green wait that sat 50 minutes without a word,
the merge limit holding eight green pull requests, and a pull request with a GitHub workflow file the
helpers' login may not merge. Each pass

  1. reads the open pull requests linked to an unfinished ticket (not Done, not Won't do) that go into an
     allowed base branch (`github.unblock_bases`, default develop; never main or a release branch: those are
     the owner's and the Release keeper's). MAX_PULLS per pass: the newest never read first, then the one
     read longest ago, so every one gets its turn. One GitHub showed as merged is not asked about again
     (ORCH-5044);
  2. keeps a green clock per pull request: open, ready, no conflict, no changes requested and every check
     passed on its newest commit. A new commit starts it again;
  3. calls one green for STUCK_MIN minutes or more stuck, unless a person merges it with a Merge card, the
     merge queue has it, or its head commit is inside another open pull request into the same base (a bundle:
     merging it alone would make the bundle clash). When GitHub does not say, nothing is merged or reported,
     and at most one such question a day goes to the owner;
  4. for a stuck one, in this order: into a base branch a merge queue merges into = one line on its ticket to
     put it in that queue, never merged here (#1809: merges went past the queue) and never a question
     (ORCH-6343: the queue checks a workflow file too and shows its own Merge card); a workflow file, an
     action it runs or the code owners file in it, or a file list that cannot tell (ghmerge.owner_change,
     the merge queue's check too, #6948; or GitHub refused the merge for a workflow) = one question to the
     owner on its ticket; no room in the merge limit = one line on its ticket with when the next place
     frees; otherwise it is merged on the checked commit as `orch ref wait --merge` merges (with the merge
     switch `github.unblock_merge` off, the default, it is only reported). Each is said once per commit;
  5. a pass that did or said something writes one note on the role ticket.

Each pass first takes back its own open question when its pull request is merged, closed, a draft, inside
another open one or goes through the merge queue; it asks again when that no longer holds.

Off until the owner names the role ticket (`orch config set github.unblock <ticket>`). Nothing happens while
automation is paused.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from pathlib import Path

from orch import brake, config, ghlimit, ghmerge, mergequeue, refs, review, runs, stuck, tickets
from orch.errors import Refused

BY = "agent:merge-unblocker"
STUCK_MIN = 15  # green this long and still open = stuck (a pass every 10 min acts within 30 min of green)
MAX_PULLS = 30  # pull requests read per pass
CLOSED_AGAIN = 24 * 3600  # a closed pull request can be reopened: asked about again after this long
FINISHED = ("done", "dropped")
MAX_MERGES = 3  # merges per pass: each waits for the pause between two merges (ghlimit.PAUSE_SECS)
DEFAULT_BASES = ("develop",)
WORKFLOW_REFUSED = re.compile(r"workflow", re.IGNORECASE)
NEVER_BASE = re.compile(r"^(main|master|release/.*)$")
BASE_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
LOCK_STALE = 15 * 60
STATE_MAX = 512 * 1024
NOTE_MAX = 3000
DOUBT_EVERY = 24 * 3600  # at most one question a day while GitHub does not say what holds a commit
HOURS_FROM = 120  # minutes: from here on a wait reads in hours
PULL_PARTS = re.compile(r"https://github\.com/([^/]+/[^/]+)/pull/([0-9]+)")
VIEW_FIELDS = "state,isDraft,mergeable,reviewDecision,baseRefName,headRefOid,statusCheckRollup"
OPTIONS = ("I merged it", "Leave it open")


# ---------------------------------------------------------------- settings


def _settings(root: Path | None) -> dict:
    if root is None:
        return {}
    try:
        got = config.read(root).get("github") or {}
    except (Refused, OSError):
        return {}
    return got if isinstance(got, dict) else {}


def role(root: Path | None) -> str | None:
    """[github] unblock: the role ticket (key or id), or None (off)."""
    v = _settings(root).get("unblock")
    v = v.strip() if isinstance(v, str) else ""
    return v if v and len(v) <= 64 else None


def merge_on(root: Path | None) -> bool:
    """[github] unblock_merge: True = merge a plain stuck pull request; False (default) = only report it."""
    return _settings(root).get("unblock_merge") is True


def bases(root: Path | None) -> list[str]:
    """[github] unblock_bases: the base branches a stuck pull request may be merged into (never main or a
    release branch, whatever is set)."""
    v = _settings(root).get("unblock_bases")
    items = [b.strip() for b in v.split(",")] if isinstance(v, str) and v.strip() else list(DEFAULT_BASES)
    return [b for b in items if isinstance(b, str) and BASE_RE.match(b) and not NEVER_BASE.match(b)]


def set_role(root: Path, value: str) -> str | None:
    """A ticket key or id turns it on (the ticket must exist); off clears it."""
    v = (value or "").strip()
    if v.lower() in ("off", "none", ""):
        config.set_key(root, "github", "unblock", None)
        return None
    t = tickets.load(root, tickets.resolve(root, v))  # an unknown ticket is refused here
    keep = str(t.get("key") or t["id"])
    config.set_key(root, "github", "unblock", keep)
    return keep


def set_merge(root: Path, value: str) -> bool:
    if value not in ("on", "off"):
        raise Refused("Choose on or off.")
    config.set_key(root, "github", "unblock_merge", value == "on")
    return value == "on"


def set_bases(root: Path, value: str) -> list[str]:
    items = [b.strip() for b in (value or "").split(",") if b.strip()]
    if not items or any(not BASE_RE.match(b) for b in items):
        raise Refused("Name the base branches separated by commas, for example develop or develop,next.")
    bad = [b for b in items if NEVER_BASE.match(b)]
    if bad:
        raise Refused(f"{bad[0]} is merged by a person or the Release keeper, never by the Merge unblocker.")
    config.set_key(root, "github", "unblock_bases", ",".join(items))
    return items


# ---------------------------------------------------------------- GitHub


class GitHub:
    """Reads pull requests and merges one, through gh. Tests pass a fake with the same four methods."""

    def view(self, url: str) -> dict | None:
        try:
            got = ghmerge._gh_plain(_gh(), ["pr", "view", url, "--json", VIEW_FIELDS], 20)
            data = json.loads(got.stdout) if got.returncode == 0 else None
        except (Refused, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("headRefOid"), str) else None

    def files(self, url: str) -> dict | None:
        """What ghmerge.owner_change reads: {"files", "headRefOid", "filesWhole"}, a renamed file with its
        old path and a list longer than gh shows read whole (#6948). None = GitHub did not say; the next pass
        asks again."""
        try:
            gh = _gh()
            got = ghmerge._gh_plain(
                gh, ["pr", "view", url, "--json", "files,changedFiles,headRefOid,baseRefName"], 20
            )
            v = json.loads(got.stdout) if got.returncode == 0 else None
            if not isinstance(v, dict) or not isinstance(v.get("files"), list):
                return None
            files, count = v["files"], v.get("changedFiles")
            moved = any(isinstance(f, dict) and f.get("changeType") in ghmerge.MOVED for f in files)
            if not moved and not ghmerge.files_cut(v):
                return v
            if type(count) is not int or count >= ghmerge.FILES_MOST:
                return v  # GitHub never lists them all: owner_change asks a person
            whole = ghmerge._all_files(
                ghmerge._gh_plain, gh, url, str(v.get("headRefOid")), str(v.get("baseRefName")), []
            )
        except (Refused, ValueError):
            return None
        if whole is None:
            return None
        rows = []
        for f in whole:
            row = {"path": f["filename"], "changeType": str(f.get("status") or "").upper()}
            rows.append(
                {**row, "previousPath": f["previous_filename"]} if f.get("previous_filename") else row
            )
        return {**v, "files": rows, "filesWhole": True}

    def inside(self, url: str, head: str, base: str) -> list[int] | None:
        """The other open pull requests into `base` that hold the commit `head`; None = GitHub did not say.
        Two with the same head hold each other: only the higher number counts as inside the lower, and never
        inside a draft (nobody could merge that one instead)."""
        m = PULL_PARTS.fullmatch(url)
        if m is None:
            return None
        repo, number = m.group(1), int(m.group(2))
        try:
            path = f"repos/{repo}/commits/{head}/pulls?per_page=100"
            got = ghmerge._gh_plain(_gh(), ["api", path], 20)
            data = json.loads(got.stdout) if got.returncode == 0 else None
            if not isinstance(data, list):
                return None
            return sorted(
                p["number"]
                for p in data
                if p["state"] == "open"
                and p["base"]["ref"] == base
                and p["number"] != number
                # a branch of this repository only (write access): a fork's pull request holds nothing here
                and str(((p["head"].get("repo") or {}).get("full_name")) or "").lower() == repo.lower()
                and (p["head"]["sha"] != head or (p["number"] < number and not p.get("draft")))
            )
        except (Refused, ValueError, KeyError, TypeError):
            return None

    def merge(self, url: str, head: str):
        """Merge as `orch ref wait --merge` does, but never wait an hour for room: only for the short pause
        between two merges. Returns a prwait.Outcome."""
        from orch import prwait

        class _Now(prwait.Live):
            def take(self, kind: str, what: str) -> bool:
                pause = ghlimit.pause_secs(kind, ghlimit.limits()[ghlimit.kind_of(kind)])
                return ghlimit.take(kind, what, wait=pause + 10)

        def same_head(now_head: str) -> str | None:
            return None if now_head == head else "it got a new commit since it was seen green"

        return prwait.run_one(url, True, timeout=5 * 60, src=_Now(url), before_merge=same_head)


def _gh() -> str:
    import shutil

    gh = shutil.which("gh")
    if gh is None:
        raise Refused("This needs the GitHub command line (gh), signed in.")
    return gh


def green(v: dict, allowed: list[str]) -> bool:
    """Open, ready, into an allowed base, no conflict, no changes requested, every check passed."""
    return (
        v.get("state") == "OPEN"
        and v.get("isDraft") is False
        and v.get("baseRefName") in allowed
        and v.get("mergeable") != "CONFLICTING"
        and v.get("reviewDecision") != "CHANGES_REQUESTED"
        and ghmerge.passed(v.get("statusCheckRollup"))
    )


# ---------------------------------------------------------------- state


def _state_path(root: Path) -> Path:
    return runs.run_dir(root) / "merge-unblock.json"


def _lock_path(root: Path) -> Path:
    return runs.run_dir(root) / "merge-unblock.lock"


def read_state(root: Path) -> dict:
    try:
        p = _state_path(root)
        if p.stat().st_size > STATE_MAX:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and isinstance(data.get("pulls", {}), dict) else {}


def _write_state(root: Path, state: dict) -> None:
    with contextlib.suppress(OSError):
        runs.run_dir(root).mkdir(parents=True, exist_ok=True)
        runs._atomic(_state_path(root), json.dumps(state, indent=1, sort_keys=True) + "\n")


def _take_lock(root: Path) -> bool:
    """One pass at a time: a pass that merges can take a few minutes (a lock left by a dead pass ages out)."""
    p = _lock_path(root)
    with contextlib.suppress(OSError):
        runs.run_dir(root).mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            with os.fdopen(fd, "w") as f:
                f.write(str(os.getpid()))
            return True
        except FileExistsError:
            try:
                if time.time() - p.stat().st_mtime < LOCK_STALE:
                    return False
                p.unlink()
            except OSError:
                return False
        except OSError:
            return False
    return False


def _drop_lock(root: Path) -> None:
    with contextlib.suppress(OSError):
        _lock_path(root).unlink()


# ---------------------------------------------------------------- what is linked


def linked(root: Path) -> list[dict]:
    """[{url, ticket id, key, merge_card}] for every pull request reference of an unfinished ticket that
    is not recorded as merged or closed, oldest ticket first."""
    out: list[dict] = []
    seen: set[str] = set()
    for t in tickets.list_all(root):
        if t.get("status") in FINISHED or not isinstance(t.get("refs"), list):
            continue
        full = t
        try:
            rows = [r for _, r in refs.all_refs(root, full)]
        except (Refused, OSError, ValueError, TypeError):
            continue
        cards = {review.merge_url(q) for q in full.get("questions") or [] if q.get("answer") is None}
        for url in stuck.open_pulls({"refs": rows}):
            if url in seen:
                continue
            seen.add(url)
            out.append(
                {"url": url, "ticket": full["id"], "key": str(full.get("key") or full["id"]),
                 "merge_card": url in cards}
            )  # fmt: skip
    return out


def _due(items: list[dict], seen: dict, now: float) -> list[dict]:
    """The links worth asking GitHub about, in the order they are read: never read first (newest ticket
    first), then the one read longest ago. A merged one never comes back; a closed one after CLOSED_AGAIN."""

    def last(item: dict) -> dict:
        rec = seen.get(item["url"])
        return rec if isinstance(rec, dict) else {}

    def at(item: dict) -> float:
        try:
            return float(last(item).get("at") or 0)
        except (TypeError, ValueError):
            return 0.0

    due = [
        i
        for i in reversed(items)
        if last(i).get("state") != "MERGED"
        and not (last(i).get("state") == "CLOSED" and now - at(i) < CLOSED_AGAIN)
    ]
    return sorted(due, key=at)  # stable: the newest first among equals


def open_cards(root: Path) -> list[tuple[str, str, str]]:
    """(ticket id, question id, pull request address) of every open question this pass asked."""
    out = []
    for t in tickets.list_all(root):
        for q in t.get("questions") or []:
            if q.get("asked_by") != BY or q.get("answer") is not None:
                continue
            m = ghmerge.PR_URL.search(str(q.get("text") or ""))
            if m:
                out.append((t["id"], q["id"], m.group(0)))
    return out


# ---------------------------------------------------------------- one pass


def _num(url: str) -> str:
    return "#" + url.rsplit("/", 1)[-1]


def _mins(secs: float) -> int:
    return max(1, int(round(secs / 60)))


def _ago(mins: int) -> str:
    return f"{mins} minutes" if mins < HOURS_FROM else f"{round(mins / 60)} hours"


def _numbers(pulls: list[int]) -> str:
    return ", ".join(f"#{n}" for n in pulls[:5])


def _queued(v: dict, url: str, queue: mergequeue.Queue) -> bool:
    """The merge queue has it, or is the way into its base branch."""
    return url.lower() in queue.waiting or str(v.get("baseRefName") or "") in queue.snapshot["bases"]


def _over(v: dict, url: str, gh, queue: mergequeue.Queue) -> str | None:
    """Why a question about merging this pull request no longer applies, else None (also when in doubt)."""
    if v.get("state") != "OPEN":
        return f"{_num(url)} is {str(v.get('state') or 'closed').lower()}."
    if v.get("isDraft") is True:
        return f"{_num(url)} is a draft now."
    if _queued(v, url, queue):
        return f"{_num(url)} goes through the merge queue, which shows its own Merge card when one is needed."
    others = gh.inside(url, v["headRefOid"], str(v.get("baseRefName") or ""))
    if others:
        return f"{_num(url)} is inside {_numbers(others)}: it lands with that one."
    return None


def _close_cards(root: Path, pulls: dict, res: dict, dry: bool, gh, queue: mergequeue.Queue) -> set[str]:
    """Take back the questions that no longer apply; the addresses of those that stay open."""
    still: set[str] = set()
    for tid, qid, url in open_cards(root):
        v = gh.view(url)
        why = None if v is None else _over(v, url, gh, queue)
        if why is None:
            still.add(url)
            continue
        if not dry:
            try:
                tickets.take_back(root, tid, qid, why, BY)
            except (Refused, OSError):
                still.add(url)
                continue
            # it may come again (the bundle is closed without merging): forget that it was asked
            told = (pulls.get(url) or {}).get("told")
            if isinstance(told, dict):
                told.pop("asked", None)
                told.pop("noted", None)
        res["closed"].append(_num(url))
        res["new"] = True
    return still


def _limit_room() -> tuple[bool, dict]:
    """(full, status row of merges): full = this hour's merges are used up (not only the short pause)."""
    try:
        row = next(r for r in ghlimit.status() if r["kind"] == "merge")
    except (StopIteration, OSError, Refused):
        return False, {}
    return row["used"] >= row["per_hour"], row


def _say(root: Path, tid: str, text: str) -> None:
    with contextlib.suppress(Refused, OSError):
        tickets.note_history(root, tid, BY, text)


def _put(res: dict, kind: str, told: dict, line: str) -> None:
    """Add a line to the result. The role ticket gets a note only for one it has not had for this commit: a
    pass reads a part of the links, so comparing whole passes would write the same lines again and again."""
    res[kind].append(line)
    if told.get("noted") != f"{kind}: {line}":
        told["noted"] = f"{kind}: {line}"
        res["new"] = True


def _ask_owner(root: Path, item: dict, mins: int, doubt: bool = False, ci: bool = True) -> bool:
    """ci: it changes a workflow or an action for certain, so the question says so."""
    check = (
        "GitHub did not say whether another open pull request already holds it: check that first. "
        if doubt
        else ""
    )
    what = "changes a GitHub workflow file or an action it runs, which " if ci else ""
    text = (
        f"Pull request {_num(item['url'])} passed its checks {_ago(mins)} ago but {what}the helpers' GitHub "
        f"login may not merge{'' if ci else ' it'}. {check}Please open it and merge it on GitHub: "
        f"{item['url']}"
    )
    try:
        tickets.ask(root, item["ticket"], text, list(OPTIONS), OPTIONS[0], BY)
    except (Refused, OSError):
        return False
    return True


def run(root: Path, *, dry_run: bool = False, now: float | None = None, gh=None) -> dict:
    """One pass: {"off"|"paused"|"busy", "merged", "asked", "closed", "inside", "limit", "reported",
    "watching", "read", "unread", "note"}. dry_run reads GitHub but writes nothing and merges nothing."""
    role_ref = role(root)
    if not role_ref:
        return {"off": True}
    if brake.paused(root) is not None:
        return {"paused": True}
    role_id = tickets.resolve(root, role_ref)
    role_t = tickets.load(root, role_id)  # the role ticket was removed: Refused, said in plain words
    now = time.time() if now is None else now
    if not dry_run and not _take_lock(root):
        return {"busy": True}
    try:
        return _pass(root, role_id, str(role_t.get("key") or role_id), dry_run, now, gh or GitHub())
    finally:
        if not dry_run:
            _drop_lock(root)


def _pass(root: Path, role_id: str, role_key: str, dry: bool, now: float, gh) -> dict:
    allowed, merging = bases(root), merge_on(root)
    st = read_state(root)
    pulls = st.get("pulls") if isinstance(st.get("pulls"), dict) else {}
    queue = mergequeue.Queue(root)
    links = linked(root)
    was = st.get("seen") if isinstance(st.get("seen"), dict) else {}
    seen = {i["url"]: was[i["url"]] for i in links if i["url"] in was}
    due = _due(links, seen, now)
    items, later = due[:MAX_PULLS], due[MAX_PULLS:]
    res: dict = {"off": False, "paused": False, "role": role_key, "merge": merging, "merged": [], "asked": [],
                 "limit": [], "reported": [], "held": [], "closed": [], "inside": [], "watching": 0,
                 "read": len(items), "unread": len(later), "new": False, "errors": []}  # fmt: skip
    # a link not read in this pass keeps its record: its green clock runs on
    keep: dict = {i["url"]: pulls[i["url"]] for i in later if i["url"] in pulls}
    carded = _close_cards(root, pulls, res, dry, gh, queue)
    full, limit_row = _limit_room()
    merges = 0
    for item in items:
        url = item["url"]
        old = pulls.get(url) if isinstance(pulls.get(url), dict) else {}
        v = gh.view(url)
        seen[url] = {"at": now, "state": str((v or {}).get("state") or "")}
        if v is None:
            res["errors"].append(f"GitHub did not show {_num(url)}")
            if old:
                keep[url] = old
            continue
        if v.get("state") != "OPEN" or not green(v, allowed):
            # merged, closed, not green or not ours: the clock stops; what was said of this commit stays
            if v.get("state") == "OPEN" and old.get("head") == v["headRefOid"] and old.get("told"):
                keep[url] = {"head": old["head"], "told": old["told"]}
            continue
        head = v["headRefOid"]
        since = float(old.get("green_since") or now) if old.get("head") == head else now
        told = old.get("told") if old.get("head") == head and isinstance(old.get("told"), dict) else {}
        rec = {"head": head, "green_since": since, "told": told}
        keep[url] = rec
        res["watching"] += 1
        green_secs = now - since
        if green_secs < STUCK_MIN * 60 or item["merge_card"] or url.lower() in queue.waiting:
            continue
        mins = _mins(green_secs)
        where = f"{_num(url)} ({item['key']})"
        if told.get("asked") or url in carded:
            continue  # the owner has the question for this commit
        others = gh.inside(url, head, str(v.get("baseRefName") or ""))
        if others:
            res["inside"].append(f"{where} in {_numbers(others)}")
            continue  # no question, no line, no merge: it lands with the other one
        if others is None:
            res["errors"].append(f"GitHub did not say whether {_num(url)} is inside another pull request")
            if now - float(st.get("doubt_asked") or 0) < DOUBT_EVERY:
                continue
        into_queue = _queued(v, url, queue)
        seen_files = {"files": []} if into_queue else gh.files(url)
        if seen_files is None or seen_files.get("headRefOid", head) != head:  # or a push came in between
            res["errors"].append(f"GitHub did not list the files of {_num(url)}")
            continue
        if ghmerge.owner_change(seen_files):  # the merge queue's check too: in doubt a person is asked
            ci = ghmerge.owned_ci(ghmerge.changed_paths(seen_files["files"]) or [])
            if not dry and _ask_owner(root, item, mins, doubt=others is None, ci=ci):
                told["asked"] = now
                if others is None:
                    st["doubt_asked"] = now
            _put(res, "asked", told, where)
            continue
        if others is None:
            continue  # in doubt nothing is merged or reported
        if full and not into_queue:
            if not told.get("limit"):
                nxt = _mins(float(limit_row.get("next_in_secs") or 60))
                line = (
                    f"Checks of {url} passed {_ago(mins)} ago; it waits for this computer's merge limit "
                    f"({limit_row.get('used')} of {limit_row.get('per_hour')} merges this hour), the next "
                    f"place frees in about {nxt} minutes. It is merged then (Merge unblocker)."
                )
                if not dry:
                    _say(root, item["ticket"], line)
                    told["limit"] = now
            _put(res, "limit", told, where)
            continue
        if not merging or into_queue:
            if not told.get("reported"):
                line = (
                    f"Checks of {url} passed {_ago(mins)} ago and nothing merged it. Put it in the merge "
                    f"queue: orch {' '.join(queue.add_args(url, item['key']))}"
                    if into_queue
                    else f"Checks of {url} passed {_ago(mins)} ago and nothing merged it. Merge it: "
                    f"orch ref wait {item['key']} --merge"
                )
                if not dry:
                    _say(root, item["ticket"], line)
                    told["reported"] = now
            _put(res, "reported", told, where)
            continue
        if merges >= MAX_MERGES:
            continue  # the next pass
        if dry:
            res["merged"].append(where + " (would merge)")
            continue
        merges += 1
        try:
            o = gh.merge(url, head)
        except Refused as e:
            res["errors"].append(f"{_num(url)}: {e}")
            continue
        if o.ok and o.status == "merged":
            keep.pop(url, None)
            _say(
                root,
                item["ticket"],
                f"{o.line} It was green {_ago(mins)} and not merged (Merge unblocker).",
            )
            with contextlib.suppress(Refused, OSError):
                tickets.ref_set(root, item["ticket"], url, "merged", BY)
            res["merged"].append(where)
            res["new"] = True
            seen[url]["state"] = "MERGED"
        elif WORKFLOW_REFUSED.search(o.line or ""):
            if _ask_owner(root, item, mins):
                told["asked"] = now
            _put(res, "asked", told, where)
        else:
            if told.get("held") != o.line:
                _say(root, item["ticket"], f"{o.line} (Merge unblocker)")
                told["held"] = o.line
            _put(res, "held", told, f"{where}: {o.line}")
        full, limit_row = _limit_room()
    acted = any(res[k] for k in ("merged", "asked", "closed", "limit", "reported", "held"))
    res["note"] = note_text(res, now) if acted else None
    if not dry:
        if res["note"] and res["new"]:
            with contextlib.suppress(Refused, OSError):
                tickets.log(root, role_id, res["note"][:NOTE_MAX], BY)
        st.pop("last_fp", None)
        st["pulls"], st["seen"] = keep, seen
        _write_state(root, st)
    return res


def note_text(res: dict, now: float) -> str:
    parts = []
    if res["merged"]:
        parts.append("merged " + ", ".join(res["merged"]))
    if res["asked"]:
        parts.append("the owner merges " + ", ".join(res["asked"]))
    if res["closed"]:
        parts.append("took back the question for " + ", ".join(res["closed"]))
    if res["limit"]:
        parts.append("waiting for the merge limit " + ", ".join(res["limit"]))
    if res["reported"]:
        parts.append("green and not merged (merging is off) " + ", ".join(res["reported"]))
    if res["held"]:
        parts.append("not merged: " + "; ".join(res["held"]))
    stamp = time.strftime("%d %b %H:%M", time.localtime(now))
    return f"Merge unblocker {stamp}: " + "; ".join(parts) + "."


def text(res: dict, dry_run: bool = False) -> str:
    if res.get("off"):
        return "The Merge unblocker is off here. Turn it on: orch config set github.unblock <role ticket>"
    if res.get("paused"):
        return "Automation is paused here: the Merge unblocker did nothing. Turn it back on: orch resume."
    if res.get("busy"):
        return "Another Merge unblocker pass is still running; this one did nothing."
    head = "Dry run, nothing written. " if dry_run else ""
    errs = (" " + "; ".join(res["errors"]) + ".") if res.get("errors") else ""
    n = res.get("unread") or 0
    more = f" {n} more not read in this pass ({MAX_PULLS} per pass); the next passes read them." if n else ""
    if not res.get("note"):
        watched = f"{res.get('watching', 0)} green pull request(s) watched, {res.get('read', 0)} read."
        return head + f"Nothing stuck: {watched}{more}{errs}"
    return head + res["note"] + more + errs
