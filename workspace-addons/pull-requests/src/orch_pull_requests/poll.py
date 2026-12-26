"""The background job's one pass: find the pull requests the tickets link, read their repositories (one GitHub call
per repository), keep what was seen in .orch/addons/pull-requests/prs.json, and refresh a ticket's links only when what it
shows changed. Tickets change only through the core (`orch pull-requests act refresh -- <ticket>`), never here.

prs.json: {"schema": "orch.pull-requests-prs/1", "polled_at", "repos": {"<owner/name>": {"polled_at", "error"?,
"own", "open": [<number>], "kept": [<number>], "line": [<number>], "turn"?}}, "prs": {"<url>": <row>}, "linked": {"<url>": {"id", "key"}}, "look": ["<ticket id>"]}
(rows from prstate.row; linked: the ticket that links each pull request in prs; look: the tickets the next pass asks
for by name; both written by the job's pass).
own: this login may change the repository; of another project's repository only linked pull requests are kept.
kept: open rows of linked pull requests the last read did not ask about. line, turn: whose turn it is (take_turn).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from . import prread as gh
from . import prstate, store


def _orch_cmd() -> list[str]:
    """How orch is started: this Python's own orch where the launcher must not be (orch.exe on Windows, or no orch
    on the PATH; orch.procs.orch_cmd, ORCH-2138), else `$ORCH_BIN` / `orch` as before."""
    try:
        from orch import procs
    except ImportError:  # no orch in this Python (the add-on's own test env)
        return [os.environ.get("ORCH_BIN") or "orch"]
    return procs.orch_cmd()


SCHEMA = "orch.pull-requests-prs/1"
FINAL = ("merged", "closed")
RETRY_SECS = 300  # a ticket refresh that failed is not tried again for this long (one orch process each)
_failed: dict[str, float] = {}  # ticket id -> when its refresh last failed (this process)
REPOS_MAX = 10  # repositories read in one pass (one GitHub call each)
CACHED_ENV = (
    "ORCH_PULL_REQUESTS_CACHED"  # set for the refresh the job starts: answer from prs.json, no GitHub call
)
ID_RE = re.compile(r"^t_[a-z0-9]{6,16}$")
REPO_IN_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:/|$)")
# GitHub's own pages, never an owner: a link to them (account settings, an organization, a user) is no repository
# (ORCH-3387: github.com/settings/security was read as repository "settings/security"; ORCH-5527: pasted pictures
# under user-attachments, advisories and Copilot)
NOT_OWNERS = frozenset(
    [
        "about",
        "account",
        "advisories",
        "apps",
        "codespaces",
        "collections",
        "contact",
        "copilot",
        "customer-stories",
        "dashboard",
        "enterprise",
        "enterprises",
        "explore",
        "features",
        "gist",
        "github-copilot",
        "issues",
        "join",
        "login",
        "logout",
        "marketplace",
        "new",
        "notifications",
        "organizations",
        "orgs",
        "password_reset",
        "pricing",
        "pulls",
        "search",
        "security",
        "sessions",
        "settings",
        "site",
        "sponsors",
        "stars",
        "team",
        "topics",
        "trending",
        "user-attachments",
        "users",
    ]
)
BY = "agent:pull-requests"
EXT = "pull-requests"  # ext.<this add-on>


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


MAX_STATE = 4 * 1024 * 1024


def state_file(root: Path) -> Path:
    return store.folder(root) / "prs.json"


def _safe_dir(root: Path, create: bool) -> Path:
    """.orch, .orch/addons and the add-on's folder: real folders inside the workspace, never links (a repo can
    plant a link there to aim the write somewhere else)."""
    d = root
    for part in state_file(root).relative_to(root).parts[:-1]:
        d = d / part
        if d.is_symlink():
            raise OSError(f"refusing a linked folder: {d}")
        if create and not d.exists():
            d.mkdir(mode=0o700)
        if d.exists() and not d.is_dir():
            raise OSError(f"not a folder: {d}")
    return d


def load(root: Path) -> dict:
    data = None
    try:
        _safe_dir(root, create=False)
        fd = os.open(state_file(root), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            raw = f.read(MAX_STATE + 1)
        if len(raw) <= MAX_STATE:
            data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        data = {"schema": SCHEMA, "polled_at": None, "repos": {}, "prs": {}}
    if not isinstance(data.get("repos"), dict):
        data["repos"] = {}
    if not isinstance(data.get("prs"), dict):
        data["prs"] = {}
    return data


def save(root: Path, data: dict) -> None:
    """A new file next to it, then rename: a planted link at prs.json is replaced, never followed. The rename
    waits out a reader holding prs.json open (Windows: the page reading it)."""
    from orch import procs

    d = _safe_dir(root, create=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".prs-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        procs.replace(tmp, state_file(root))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- the orch CLI


SKIPPED = "Could not read the ticket list; kept the last read."


def _in_core(root: Path) -> bool:
    """ORCH_BIN is this very orch, so its core can be asked in this process."""
    from orch import procs, reads

    cmd = _orch_cmd()
    name = cmd[0] if os.path.dirname(cmd[0]) else shutil.which(cmd[0])
    return cmd == procs.orch_python_argv() or reads.same_orch(name)


def _here(root: Path, args: tuple):
    """(exit code, JSON) of a read the core answers in this process (orch.reads.call) when ORCH_BIN is this very
    orch, or None to start the command (ORCH-5741: the watcher started an orch every minute to list the tickets)."""
    try:
        from orch import reads

        if not _in_core(root):
            return None
        return reads.call(Path(root), [*args, "--json"], timeout=60.0)
    except Exception:  # noqa: BLE001 - whatever went wrong, the command gets its chance
        return None


def orch(root: Path, *args: str, env: dict | None = None, timeout: int = 60):
    """`$ORCH_BIN <args> --json` → parsed JSON, or None on any failure."""
    if args[:2] in (("ticket", "list"), ("ticket", "show")) and not env:
        got = _here(root, args)
        if got is not None:
            return got[1] if got[0] == 0 else None
    head, tail = list(args), []
    if "--" in head:
        cut = head.index("--")
        head, tail = head[:cut], head[cut:]
    cmd = [*_orch_cmd(), *head, "--json", *tail]
    try:
        p = subprocess.run(
            cmd,
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            env={**os.environ, **(env or {})},
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    try:
        return json.loads(p.stdout)
    except ValueError:
        return None


def _listed(root: Path, *flags: str) -> list[dict] | None:
    data = orch(root, "ticket", "list", *flags)
    items = data.get("tickets") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return None
    return [t for t in items if isinstance(t, dict) and isinstance(t.get("id"), str) and ID_RE.match(t["id"])]


def tickets(root: Path) -> list[dict] | None:
    """Every ticket, or None when `orch ticket list` failed (a timeout on a busy machine): never read as "no
    tickets", or the pass would drop every repository and pull request it keeps (ORCH-3813). 105 MB at 10,000
    tickets: for a person's look, not for the pass every minute (watched)."""
    return _listed(root, "--all")


def _part(t: dict) -> dict:
    """What a pass reads of a ticket."""
    ext = (t.get("ext") or {}).get(EXT)
    return {
        **{k: t.get(k) for k in ("id", "key", "title", "status", "refs")},
        "ext": {} if ext is None else {EXT: ext},
    }


_kept: dict[str, object] = {}  # workspace -> the core's ticketindex.Kept of this process


def _changed_only(root: Path, look: set[str] | None) -> dict[str, dict] | None:
    """{id: _part} of the tickets a pass is about (`look` None: of every ticket), by the core in this process: only
    files that changed since the last pass are read, one at a time (ORCH-5790: the first pass held all 105 MB at
    once, and the watcher kept that memory). None: the lists are asked as before (another orch, an older core)."""
    try:
        from orch import ticketindex

        if not _in_core(root):
            return None
        kept = _kept.setdefault(str(root), ticketindex.Kept(_part))
        rows = kept.read(
            root,
            lambda r: look is None or open_ticket(r) or EXT in (r.get("ext") or ()) or r["id"] in look,
        )
    except Exception:  # noqa: BLE001 - whatever went wrong, the lists get their chance
        return None
    return {t["id"]: t for t in rows}


def watched(root: Path, data: dict) -> list[dict] | None:
    """The tickets a pass is about: those not finished, the finished ones with this add-on's data, and by name
    (data["look"], kept by the last pass) a ticket that was open then and one finished before its pull request
    was ever read. None as `tickets`. The first pass, without that list, reads every ticket once (ORCH-5741)."""
    look = data.get("look")
    if not isinstance(look, list):
        every = _changed_only(root, None)
        return tickets(root) if every is None else list(every.values())
    out = _changed_only(root, {x for x in look if isinstance(x, str)})
    if out is None:
        rows, own = _listed(root), _listed(root, "--all", "--ext", EXT)
        if rows is None or own is None:
            return None
        out = {t["id"]: t for t in [*own, *rows]}
    for tid in look:
        if not isinstance(tid, str) or not ID_RE.match(tid) or tid in out:
            continue
        t = orch(root, "ticket", "show", tid)
        if isinstance(t, dict) and t.get("id") == tid:
            out[tid] = t
        elif (Path(root) / ".orch" / "tickets" / f"{tid}.json").exists():
            return None  # there, but not readable now: no pass rather than a forgotten pull request
    return list(out.values())


def look_again(ts: list[dict], data: dict) -> list[str]:
    """The tickets the next pass asks for by name (watched)."""
    return sorted(
        t["id"]
        for t in ts
        if open_ticket(t)
        or (
            EXT not in (t.get("ext") or {})
            and any(ln["status"] not in FINAL or ln["url"] in data["prs"] for ln in links(t))
        )
    )


# ---------------------------------------------------------------- what the tickets link


def links(t: dict) -> list[dict]:
    """The ticket's pull request links: [{url, repo, number, status, title}]."""
    out = []
    for r in t.get("refs") or []:
        if not isinstance(r, dict):
            continue
        p = prstate.parse_url(r.get("url") or "")
        if p:
            out.append(
                {
                    "url": f"https://github.com/{p[0]}/pull/{p[1]}",
                    "ref_url": r["url"],
                    "repo": p[0],
                    "number": p[1],
                    "status": r.get("status"),
                    "title": r.get("title"),
                }
            )
    return out


def open_ticket(t: dict) -> bool:
    return t.get("status") not in ("done", "dropped")


def plan(ts: list[dict]) -> dict[str, list[int]]:
    """{repo: [linked pull request numbers still worth asking about]}: the repositories the open tickets link (a
    pull request, an issue or the repository itself), and every link not yet merged or closed."""
    want: dict[str, set[int]] = {}
    for t in ts:
        if open_ticket(t):
            for r in t.get("refs") or []:
                m = REPO_IN_URL.match(str((r or {}).get("url") or "")) if isinstance(r, dict) else None
                if m and m[1].split("/")[0].lower() not in NOT_OWNERS:
                    want.setdefault(m[1], set())
        for ln in links(t):
            if ln["status"] not in FINAL:
                want.setdefault(ln["repo"], set()).add(ln["number"])
    ordered = sorted(want, key=lambda r: (-len(want[r]), r.lower()))[:REPOS_MAX]
    return {r: sorted(want[r]) for r in ordered}


def ticket_of(ts: list[dict]) -> dict[str, dict]:
    """{pull request url: {"id", "key"}} for linked pull requests (an open ticket wins over a finished one)."""
    out: dict[str, dict] = {}
    for t in sorted(ts, key=open_ticket):
        for ln in links(t):
            out[ln["url"]] = {"id": t["id"], "key": t.get("key") or t["id"], "title": t.get("title") or ""}
    return out


# ---------------------------------------------------------------- one pass


def _numbers(value) -> list[int]:
    """The whole numbers of a list kept in prs.json, each once (a file damaged by hand never stops a pass)."""
    items = value if isinstance(value, list) else []
    return list(dict.fromkeys(n for n in items if isinstance(n, int) and not isinstance(n, bool)))


def take_turn(repo: str, nums: list[int], rec: dict, data: dict, got: dict, fetch) -> set[int]:
    """One read looks up only the newest LINKED_MAX linked numbers; the older ones take turns here, up to
    LINKED_MAX more per pass in one more call, else a pull request that merges is never seen (ORCH-6208). What
    GitHub answers is added to got["linked"]. Returns the linked numbers this read asked about.

    First the ones not in rec["line"] (new here, or gone from the open list since the last pass: probably merged),
    then the one asked longest ago. A merged one is never asked again. When the call fails, the numbers it asked
    keep their place and the next one asks half as many (rec["turn"]); one that fails alone goes to the end, so it
    holds up nobody."""
    linked, want = got["linked"], set(nums)
    linked.update({r["number"]: r for r in got["open"] if r["number"] in want and r["number"] not in linked})
    asked = set(sorted(want, reverse=True)[: gh.LINKED_MAX]) | set(linked)
    merged = {
        r.get("number") for r in data["prs"].values() if r.get("repo") == repo and r.get("state") == "MERGED"
    }
    line = [n for n in _numbers(rec.get("line")) if n not in asked and n not in merged]
    rest = want - asked - merged
    waiting = [*sorted(rest - set(line), reverse=True), *[n for n in line if n in rest]]
    if waiting:
        size = rec.get("turn")
        size = size if isinstance(size, int) and 0 < size < gh.LINKED_MAX else gh.LINKED_MAX
        batch = waiting[:size]
        try:
            linked.update(fetch(repo, batch, with_open=False)["linked"])
        except gh.GhError:  # the first call's answer still counts
            rec["turn"] = max(1, len(batch) // 2)
            if len(batch) > 1:
                batch = []
        else:
            rec["turn"] = min(gh.LINKED_MAX, size * 2)
            asked |= set(batch)
        line = [*[n for n in line if n not in batch], *batch]
    rec["line"] = line
    return asked


def read(
    root: Path, want: dict[str, list[int]], data: dict, fetch=gh.fetch, one_ticket: bool = False
) -> dict:
    """Read each repository (one call, two with more than LINKED_MAX linked) and merge the answer into `data` (in
    place). Returns data.
    one_ticket: a look for one ticket (refresh_one), which asks only about that ticket's links: what the last
    pass kept for the other tickets stays listed, in a repository of this login too (its open list ends at OPEN_MAX)."""
    stamp = now()
    for repo, nums in want.items():
        rec = data["repos"].setdefault(repo, {})
        try:
            got = fetch(repo, nums)
        except gh.GhError as e:
            rec.update({"polled_at": stamp, "error": str(e)})
            continue
        rec.pop("error", None)
        rec["polled_at"] = stamp
        # another project's repository (a ticket names it, this login cannot change it): only the pull requests a
        # ticket links are kept, never its whole open list (100 rows of other projects, ORCH-2633)
        rec["own"] = bool(got.get("own", True))
        asked = take_turn(repo, nums, rec, data, got, fetch)
        shown = got["open"] if rec["own"] else [r for r in got["linked"].values() if r.get("state") == "OPEN"]
        fresh = {r["url"]: r for r in [*shown, *got["linked"].values()]}
        # a linked one this read did not ask about (not its turn, or a look for one ticket, which asks only about its
        # own links): its row stays, marked as kept, so its ticket does not change back and forth between turns
        was = data.get("linked") or {}
        keep = [
            r
            for u, r in data["prs"].items()
            if r.get("repo") == repo
            and r.get("state") == "OPEN"
            and u not in fresh
            and r.get("number") not in asked
            and (u in was or r.get("number") in nums)
        ]
        if not rec["own"] or one_ticket:
            shown = [*shown, *keep]
        rec["open"] = [r["number"] for r in shown]
        rec["kept"] = [r["number"] for r in keep]
        for url, r in fresh.items():
            data["prs"][url] = settled(data["prs"].get(url), r)
        # an open row this read asked about and GitHub did not answer, or that no ticket links and the open list no
        # longer has: old news, never shown as the truth (a merged one read as blocked, #2662)
        stay = {*fresh, *[r["url"] for r in keep]}
        for url, r in list(data["prs"].items()):
            if r.get("repo") == repo and r.get("state") == "OPEN" and url not in stay:
                del data["prs"][url]
    data["polled_at"] = stamp
    keep_queue_verdict(root, data)
    return data


FRESH_SECS = 180  # the watchers trust a read this long (the same round reads just before them)


def _stamp(text) -> float | None:
    try:
        return datetime.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def fresh(root: Path, at: float, max_age: float = FRESH_SECS) -> dict[str, dict]:
    """{pull request key (owner/name#n, lower case): row} from prs.json, only of repositories read without an error
    in the last max_age seconds before `at`. The Merge when green and failed-checks watchers look here first and ask
    GitHub only when a row says they could have something to do (ORCH-3818: before, every linked open pull request
    cost one or two GitHub reads every minute). A row kept from an earlier read ("kept") is left out: the watchers ask
    GitHub about it. {} when prs.json is missing or old: the watchers then ask GitHub."""
    try:
        data = load(root)
    except Exception:  # noqa: BLE001 - an unreadable prs.json only costs the GitHub reads it would save
        return {}
    ok: dict[str, set[int]] = {}  # repository -> the numbers whose row is older than its last read
    for repo, rec in data["repos"].items():
        t = _stamp(rec.get("polled_at")) if isinstance(rec, dict) and not rec.get("error") else None
        if t is not None and 0 <= at - t <= max_age:
            ok[repo.lower()] = set(_numbers(rec.get("kept")))
    out: dict[str, dict] = {}
    for r in data["prs"].values():
        if not isinstance(r, dict) or not isinstance(r.get("number"), int):
            continue
        repo = str(r.get("repo") or "").lower()
        if (
            repo in ok
            and r["number"] not in ok[repo]
            and isinstance(r.get("head_sha"), str)
            and r["head_sha"]
        ):
            out[f"{repo}#{r['number']}"] = r
    return out


KNOWN_MERGE = ("ready", "blocked", "behind", "conflict")


def settled(old: dict | None, new: dict) -> dict:
    """The row to keep: GitHub says "unknown" while it works out whether a pull request can merge (after the base
    moved, say). On the same open head that never replaces a state known before, so a ticket does not flip between
    Blocked and Not known yet on every pass (#2118)."""
    same = (
        isinstance(old, dict)
        and new.get("merge") == "unknown"
        and old.get("merge") in KNOWN_MERGE
        and new.get("state") == old.get("state") == "OPEN"
        and new.get("draft") == old.get("draft")
        and new.get("head_sha") and new.get("head_sha") == old.get("head_sha")
    )  # fmt: skip
    if not same:
        return new
    out = {**new, "merge": old["merge"]}
    out["status"] = prstate.status_word(out)
    return out


def merged_row(r: dict) -> dict:
    """A row as merged: merged is final, whatever an older read still says (#1639, #2083)."""
    out = {**r, "state": "MERGED", "merge": "merged"}
    out["status"] = prstate.status_word(out)
    return out


def end_merged_in_queue(root: Path, data: dict) -> list[str]:
    """Waiting merge queue entries GitHub shows merged leave the line as merged, so the list and `queue add
    --wait` end (#1458). Returns their addresses."""
    try:
        rows = store.read(root)
    except Exception:  # noqa: BLE001 - a damaged queue file must not stop the refresh
        return []
    waiting = [q for q in rows if q.get("state") == store.WAITING]
    if not waiting:
        return []
    from .runner import end_merged, pr_key

    # by the pull request, not by its spelling: a row keeps the capitals of the ticket's link (Acme/App), the
    # queue one spelling in lower case, so a look-up by address never found such a repository's rows
    seen = {pr_key(u): r for u, r in data["prs"].items() if isinstance(r, dict)}
    done = []
    for q in waiting:
        k = pr_key(q["url"])
        if k and (seen.get(k) or {}).get("state") == "MERGED" and end_merged(root, q["url"]):
            done.append(q["url"])
    return done


def keep_queue_verdict(root: Path, data: dict) -> None:
    """A pull request the queue dropped for a red group keeps "checks failed" until it gets a new commit or is
    added again: its own checks are green, so GitHub alone would show it as ready to merge again (ORCH-910)."""
    try:
        rows = store.read(root)
    except Exception:  # noqa: BLE001 - a damaged queue file must not stop the refresh
        return
    for url, r in data["prs"].items():
        if r.get("state") != "OPEN" or r.get("status") in ("checks failed", "draft", "closed", "merged"):
            continue
        if store.red_for(rows, url, r.get("head_sha") or ""):
            r["status"] = "checks failed"


def answer(t: dict, data: dict) -> dict:
    """What `act refresh` prints for one ticket (contracts/addon-manifest.md, Act: refresh), from `data`."""
    out, rows = [], []
    for ln in links(t):
        r = data["prs"].get(ln["url"])
        if r is None:
            continue
        if ln["status"] == "merged" and r.get("state") != "MERGED":
            r = merged_row(r)  # the queue or a person said merged: GitHub may still list it open for a moment
        rows.append(r)
        item = {"url": ln["ref_url"], "status": r["status"]}
        if not ln.get("title") and r.get("title"):
            item["title"] = r["title"]
        out.append(item)
    res: dict = {"ticket": t["id"], "refs": out}
    ext = prstate.ext_of(rows)
    if ext:
        res["ext"] = {EXT: ext}
    if not links(t):
        res["say"] = "This ticket links no pull request."
    elif not rows:
        res["say"] = "Its pull requests could not be read yet."
    return res


def differs(t: dict, res: dict) -> bool:
    """True when the ticket shows something else than `res` would write."""
    cur = {r.get("url"): r for r in t.get("refs") or [] if isinstance(r, dict)}
    for item in res["refs"]:
        have = cur.get(item["url"]) or {}
        if have.get("status") != item["status"] or ("title" in item and not have.get("title")):
            return True
    want = (res.get("ext") or {}).get(EXT) or {}
    have = (t.get("ext") or {}).get(EXT) or {}
    return any(have.get(k) != v for k, v in want.items())


def apply(root: Path, ts: list[dict], data: dict) -> list[str]:
    """Refresh each ticket whose links show something else now. Returns the ticket ids refreshed."""
    done = []
    for t in ts:
        # the core refuses every write by an add-on to a closed ticket (guard closed_ticket): asking each pass
        # only fills the debug log and trips the ticket_op_refused health check (ORCH-418)
        if not links(t) or not open_ticket(t):
            continue
        res = answer(t, data)
        if res["refs"] and differs(t, res):
            if time.monotonic() - _failed.get(t["id"], -RETRY_SECS) < RETRY_SECS:
                continue  # it failed a moment ago: not one more process every pass
            got = orch(
                root, "pull-requests", "act", "refresh", "--by", BY, "--", t["id"], env={CACHED_ENV: "1"}
            )
            if got is None:
                _failed[t["id"]] = time.monotonic()
            else:
                _failed.pop(t["id"], None)
                done.append(t["id"])
    return done


def forget(data: dict, want: dict[str, list[int]]) -> None:
    """A repository no open ticket names any more is no longer read: drop it and the open pull requests kept from
    its last read, so the page never shows them as today's truth (ORCH-2633). A number no ticket links any more leaves
    the line."""
    for repo, rec in data["repos"].items():
        rec["line"] = [n for n in _numbers(rec.get("line")) if n in want.get(repo, ())]
    for repo in [r for r in data["repos"] if r not in want]:
        del data["repos"][repo]
        for url, r in list(data["prs"].items()):
            if r.get("repo") == repo and r.get("state") == "OPEN":
                del data["prs"][url]


def once(root: Path, fetch=gh.fetch) -> dict:
    """One pass of the background job: {"repos", "prs", "refreshed", "errors"}, plus "skipped" when the tickets
    could not be read: then the pass changes nothing and the page keeps the last good read (ORCH-3813)."""
    data = load(root)
    ts = watched(root, data)
    if ts is None:
        return {"repos": [], "prs": len(data["prs"]), "refreshed": [], "errors": {}, "skipped": SKIPPED}
    want = plan(ts)
    read(root, want, data, fetch)
    forget(data, want)
    linked = ticket_of(ts)
    for url, r in list(data["prs"].items()):  # a finished pull request no ticket links any more: forget it
        if r.get("state") != "OPEN" and url not in linked:
            del data["prs"][url]
    # which ticket links each kept pull request, as of this pass: the page reads it from here instead of every
    # ticket in full (at 2,600 tickets that read took longer than the page may wait, ORCH-2529)
    data["linked"] = {u: {"id": t["id"], "key": t["key"]} for u, t in linked.items() if u in data["prs"]}
    data["look"] = look_again(ts, data)
    save(root, data)
    end_merged_in_queue(root, data)
    refreshed = apply(root, ts, data)
    errors = {r: data["repos"][r]["error"] for r in want if data["repos"].get(r, {}).get("error")}
    return {"repos": list(want), "prs": len(data["prs"]), "refreshed": refreshed, "errors": errors}


def refresh_one(root: Path, t: dict, cached: bool, fetch=gh.fetch) -> dict:
    """`orch pull-requests act refresh -- <ticket>`: the job's own call answers from prs.json; a person's click or a
    helper looks the ticket's pull requests up at GitHub first (one call per repository)."""
    data = load(root)
    if not cached and links(t):
        want: dict[str, list[int]] = {}
        for ln in links(t):
            want.setdefault(ln["repo"], []).append(ln["number"])
        read(root, want, data, fetch, one_ticket=True)
        errors = [data["repos"][r].get("error") for r in want if data["repos"][r].get("error")]
        try:
            save(root, data)
        except OSError:
            pass
        res = answer(t, data)
        if errors and not res["refs"]:
            res["say"] = errors[0]
        return res
    return answer(t, data)
