"""The merge queue file of one workspace: `.orch/addons/pull-requests/queue.json`.

Entries keep their order. States: waiting (in line), running (in the group being checked), merged, out (left
the queue; `why` says why). Every change reads, changes and writes the file under a short lock folder, so the
runner and a helper adding a pull request never lose each other's change.

`groups.json` (same lock) lists every group branch from just before its push until its pull request is closed
and its branch deleted, so an error, a crash or a full write limit never leaves one behind for good. It also keeps
what the runner knows about red groups (ORCH-4929), so a fresh runner goes on where the last one stopped: `red`,
the last red group per repository and base branch, and `split`, the parts of a red group still to check.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


class Refused(Exception):
    """A plain-words refusal for the person or helper."""


PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]{1,9})")
WAITING, RUNNING, MERGED, OUT = "waiting", "running", "merged", "out"
FINISHED = (MERGED, OUT)
LOCK_SECS = 10.0
LOG_MAX = 1_000_000  # bytes: runner.log and watch.log are moved to NAME.1 (and NAME.1 to NAME.2) above this
KEEP_FINISHED = 500  # finished entries kept for `queue list` and `queue audit` (a busy night: 64)


def folder(root: Path) -> Path:
    return root / ".orch" / "addons" / "pull-requests"


def rotate_log(path: Path, max_bytes: int | None = None, keep: int = 2) -> None:
    """Before a background start opens its log for append: a log over max_bytes becomes path.1, the old .1 becomes
    .2 (keep old files in all), the oldest is dropped. Same idea as Monitor's audit log; never raises."""
    with contextlib.suppress(OSError):
        if not path.exists() or path.stat().st_size <= (LOG_MAX if max_bytes is None else max_bytes):
            return
        for i in range(keep - 1, 0, -1):
            old = path.with_name(f"{path.name}.{i}")
            if old.exists():
                os.replace(old, path.with_name(f"{path.name}.{i + 1}"))
        os.replace(path, path.with_name(f"{path.name}.1"))


def _file(root: Path) -> Path:
    return folder(root) / "queue.json"


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_url(url: str) -> tuple[str, int]:
    """(owner/name in lower case, number): GitHub names do not care about case, so one pull request has one
    spelling in the queue."""
    m = PR_URL.fullmatch((url or "").strip())
    if m is None:
        raise Refused(
            f"'{url}' is not a GitHub pull request address (https://github.com/owner/name/pull/12)."
        )
    return m[1].lower(), int(m[2])


def canonical(url: str) -> str:
    repo, number = parse_url(url)
    return f"https://github.com/{repo}/pull/{number}"


def read(root: Path, strict: bool = False, *, require_file: bool = False) -> list[dict]:
    """The entries. No file yet: none. A file that cannot be read now (Windows: being replaced) is read again a
    few times; strict (inside change) refuses a damaged file instead of starting over with an empty queue."""
    for i in range(20):
        try:
            text = _file(root).read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            if require_file:
                raise
            return []
        except OSError:
            if i == 19:
                raise Refused(
                    "The merge queue file cannot be read right now. Try again in a minute."
                ) from None
            time.sleep(0.05)
    try:
        data = json.loads(text)
    except ValueError:
        if strict:
            raise Refused(
                f"The merge queue file is damaged: {_file(root)}. Move it away to start over."
            ) from None
        return []
    rows = data.get("entries") if isinstance(data, dict) else None
    if not require_file and not isinstance(rows, list):
        rows = None  # a number or true where the list belongs: another shape, read as empty like the others
    if require_file and (
        not isinstance(rows, list)
        or not all(isinstance(r, dict) and isinstance(r.get("url"), str) for r in rows)
    ):
        raise Refused("The merge queue entries cannot be read. Check the queue file.")
    out = [r for r in rows or [] if isinstance(r, dict) and isinstance(r.get("url"), str)]
    for r in out:
        # a file from before entries had an id: the same one on every read, kept at the next write
        if not r.get("id"):
            r["id"] = hashlib.sha1(f"{r['url']}|{r.get('added')}".encode()).hexdigest()[:12]
    return out


def _write(root: Path, rows: list[dict]) -> None:
    done = [r for r in rows if r.get("state") in FINISHED]
    drop = {id(r) for r in done[:-KEEP_FINISHED]} if len(done) > KEEP_FINISHED else set()
    rows = [r for r in rows if id(r) not in drop]
    for r in rows:  # a hold ends with its round, and its end is fixed when it starts
        if r.get("state") != RUNNING or not r.get("held"):
            r.pop("held", None)
            r.pop("held_until", None)
        else:
            r.setdefault("held_until", time.time() + HELD_SECS)
    _write_file(_file(root), {"entries": rows}, ".queue-")
    _write_held(root, rows)


# The branches a helper's push is refused for while their group is checked. The core's before-tool guard reads
# this file (orch.pushhold) and says `why`; it knows nothing of the queue.
HELD_SECS = 6 * 3600  # a runner that died holds nothing for longer


def _held_file(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "held-branches.json"


def _write_held(root: Path, rows: list[dict]) -> None:
    held = [
        {
            "repo": r.get("repo"),
            "branch": r["held"],
            "until": r["held_until"],
            "why": (
                f"The merge queue is checking this branch right now ({r.get('url')}), so it takes no push. Wait "
                "for the verdict on your ticket; more work after a merge goes in a new pull request. Do not take "
                "it out to add work: in a running group that cancels the whole group, and every other member is "
                "checked again. Only if it must not merge as it is: orch pull-requests queue remove {r.get('url')}"
            ),
        }
        for r in rows
        if r.get("state") == RUNNING and r.get("held") and not r.get("leave")
    ]
    if held:
        _held_file(root).parent.mkdir(parents=True, exist_ok=True)
        _write_file(_held_file(root), {"held": held}, ".held-")
    else:
        _held_file(root).unlink(missing_ok=True)


def held_branches(root: Path) -> list[dict]:
    try:
        return json.loads(_held_file(root).read_text(encoding="utf-8"))["held"]
    except (OSError, ValueError, KeyError):
        return []


def _write_file(path: Path, data: dict, prefix: str) -> None:
    """A whole file or none, through the core's one writer: a replace that fails (Windows: another program
    holds the file) leaves no temp file in the folder (ORCH-5596)."""
    from orch import procs

    procs.write_text_atomic(path, json.dumps(data, indent=1), prefix=prefix)


STALE_SECS = 30.0  # the queue lock is held for milliseconds: one this old without a living owner is stale


def take_lock(lock: Path, stale_after: float | None) -> bool:
    """Make the lock folder; True when ours. A lock whose owner is verifiably gone (or, with stale_after, one
    with no owner file older than that) is moved aside first, by one atomic rename: only one taker wins."""
    from orch import procs

    try:
        lock.mkdir()
    except FileExistsError:
        try:
            holder = (lock / "owner").read_text(encoding="utf-8")
        except OSError:
            holder = ""
        try:
            age = time.time() - lock.stat().st_mtime
        except OSError:
            return False
        dead = procs.owner_dead(holder) if holder else stale_after is not None and age > stale_after
        if not dead:
            return False
        aside = lock.with_name(f"{lock.name}.stale-{os.getpid()}-{time.monotonic_ns()}")
        try:
            lock.rename(aside)
        except OSError:
            return False  # someone else moved it first
        try:
            moved = (aside / "owner").read_text(encoding="utf-8")
        except OSError:
            moved = ""
        if moved != holder:  # a new owner took it between our look and the rename: give it back
            if not lock.exists():
                with contextlib.suppress(OSError):
                    aside.rename(lock)
            return False
        _drop_lock(aside)
        try:
            lock.mkdir()
        except FileExistsError:
            return False
    (lock / "owner").write_text(procs.own_token(), encoding="utf-8")
    return True


@contextmanager
def locked(root: Path):
    """Hold the queue's short lock while reading and writing the file."""
    d = folder(root)
    d.mkdir(parents=True, exist_ok=True)
    lock = d / "queue.lock"
    end = time.monotonic() + LOCK_SECS
    while not take_lock(lock, STALE_SECS):
        if time.monotonic() > end:
            raise Refused("The merge queue file stays locked. Try again in a minute.")
        time.sleep(0.05)
    try:
        yield
    finally:
        _drop_lock(lock)


def _drop_lock(lock: Path) -> None:
    try:
        (lock / "owner").unlink()
    except OSError:
        pass
    try:
        lock.rmdir()
    except OSError:
        pass


def change(root: Path, fn):
    """Run fn(rows) under the lock; it changes rows in place and may return a value."""
    with locked(root):
        rows = read(root, strict=True)
        out = fn(rows)
        _write(root, rows)
        return out


def find(rows: list[dict], url: str) -> dict | None:
    """The entry of this pull request that is not finished (there is at most one), else the newest one. Not by
    place alone: an entry moved to the front (back_to_front, --first) can stand before an older finished one."""
    mine = [r for r in rows if r.get("url") == url]
    return next((r for r in mine if r.get("state") not in FINISHED), mine[-1] if mine else None)


def red_for(rows: list[dict], url: str, sha: str) -> dict | None:
    """The newest entry of this pull request when the queue sent it back as red on the commit `sha`: it stays
    failed until a new commit or a new add, however green its own checks are (ORCH-910)."""
    mine = find(rows, canonical(url))
    return mine if mine and sha and mine.get("state") == OUT and mine.get("red_head") == sha else None


def back_for(rows: list[dict], url: str, sha: str) -> dict | None:
    """The newest entry of this pull request when the queue sent it back on the commit `sha`, for red checks or for
    another reason somebody must repair: until a new commit or a new add (ORCH-6599)."""
    mine = find(rows, canonical(url))
    if not mine or not sha or mine.get("state") != OUT:
        return None
    return mine if sha in (mine.get("back_head"), mine.get("red_head")) else None


def _to_front(rows: list[dict], row: dict) -> None:
    """Insert row before every waiting entry not marked first (running entries keep their place)."""
    at = next((i for i, r in enumerate(rows) if r.get("state") == WAITING and not r.get("first")), len(rows))
    rows.insert(at, row)


def clicked(root: Path, url: str, seen: str | None, head: str | None) -> tuple[dict, int] | None:
    """ORCH-6107: a person said Merge on the card of a waiting entry at commit seen; head: that commit while it is
    still the pull request's newest one, else None (no turn at the front). It goes behind the fixes (first) and
    the ones clicked before it, ahead of every other waiting entry. (the entry, how many wait ahead of it), or None
    when it does not wait."""

    def go(rows):
        row = find(rows, url)
        if row is None or row.get("state") != WAITING:
            return None
        row.pop("waited_turn", None)
        row.update(click_seen=seen, clicked=head)
        if head and not row.get("first"):
            rows.remove(row)
            at = next(
                (
                    i
                    for i, r in enumerate(rows)
                    if r.get("state") == WAITING and not r.get("first") and not r.get("clicked")
                ),
                len(rows),
            )
            rows.insert(at, row)
        line = [r for r in rows if r.get("state") == WAITING]
        return dict(row), next(i for i, r in enumerate(line) if r is row)

    return change(root, go)


def add(
    root: Path, url: str, ticket: str | None, by: str, first: bool = False, move: bool = False, **extra
) -> tuple[dict, bool]:
    """Put a pull request at the end of the line. Already waiting or running: that entry, not a second one.
    first: it fixes the red base branch; it goes ahead of every waiting entry not marked first.
    move: somebody named the ticket, so an entry already in line goes to it and keeps its place (#5784).
    extra: what was seen at add time (base, login)."""
    repo, number = parse_url(url)
    url = f"https://github.com/{repo}/pull/{number}"

    def go(rows):
        old = find(rows, url)
        if old and old.get("state") not in FINISHED:
            old.pop("leave", None)  # asked out while its group ran, then wanted again: it stays
            if ticket and (move or not old.get("ticket")):
                old["ticket"] = ticket
            if extra.get("check_only"):
                old["check_only"] = True
            if first and not old.get("first"):
                old["first"] = True
                if old.get("state") == WAITING:
                    rows.remove(old)
                    _to_front(rows, old)
            return dict(old), False
        row = {
            "id": uuid.uuid4().hex[:12],
            "url": url,
            "repo": repo,
            "number": number,
            "ticket": ticket,
            "by": by,
            "added": now(),
        }
        row.update(extra, state=WAITING, why="waiting in line")
        if old and old.get("proved"):  # the commit its own queue group was green on (ORCH-6107)
            row["proved"] = old["proved"]
        if old and old.get("check_only"):  # a person merges it: the queue only ever checks it (ORCH-6658)
            row["check_only"] = True
        if first:
            row["first"] = True
            _to_front(rows, row)
        else:
            rows.append(row)
        return dict(row), True

    return change(root, go)


def only_check(root: Path, urls: set[str]) -> None:
    """From now on the queue only checks these and a person merges them (ORCH-6686). Nothing else about them
    changes: one asked out while its group runs still leaves."""

    def go(rows):
        for r in rows:
            if r.get("url") in urls and r.get("state") not in FINISHED:
                r["check_only"] = True

    change(root, go)


def _left(row: dict) -> bool:
    """An entry asked out while its group was checked (remove) leaves now, as if it had been waiting."""
    if not row.get("leave"):
        return False
    row.update(state=OUT, why=f"taken out by {row.pop('leave')}", ended=now())
    return True


def remove(root: Path, url: str, by: str) -> bool:
    """Take an entry out. One in the group being checked now is noted (`leave`, still running): the runner ends
    that group and the entry leaves with it (Runner.stop_for, _left). False: it is not in the queue."""
    url = canonical(url)

    def go(rows):
        old = find(rows, url)
        if old is None or old.get("state") in FINISHED:
            return False
        if old.get("state") == RUNNING and not old.get(
            "split"
        ):  # split: it waits for its part, so it goes now
            old["leave"] = by
            return True
        old.update(state=OUT, why=f"taken out by {by}", ended=now())
        return True

    return change(root, go)


def set_state(root: Path, url: str, state: str, why: str, entry: str | None = None, **extra) -> dict | None:
    """Change the newest entry of url that is not finished. Returns a copy of it, or None. entry: only the entry
    with this id; one taken out and added again meanwhile is another one (#6339)."""

    def go(rows):
        row = find(rows, url)
        if row is None or row.get("state") in FINISHED or (entry and row.get("id") != entry):
            return None
        row.update(state=state, why=why, **extra)
        if state in FINISHED:
            row["ended"] = now()
        return dict(row)

    return change(root, go)


def back_to_front(root: Path, urls: list[str], why: str, not_before: float | None = None) -> None:
    """Running entries that did not finish go back to waiting, ahead of the others (they waited longest).
    not_before: a unix time before which the runner does not take them again."""

    def go(rows):
        moved = [r for r in rows if r.get("url") in urls and r.get("state") == RUNNING]
        for r in moved:
            if _left(r):
                continue
            rows.remove(r)
            r.update(state=WAITING, why=why)
            r.pop("group", None)
            r.pop("taken", None)
            r.pop("split", None)
            if not_before:
                r["not_before"] = not_before
            else:
                r.pop("not_before", None)
        first = next((i for i, r in enumerate(rows) if r.get("state") not in FINISHED), len(rows))
        rows[first:first] = [r for r in moved if r.get("state") == WAITING]

    change(root, go)


def claim(root: Path, batch: list[dict]) -> list[dict]:
    """Mark the batch running in one step; an entry taken out or added again meanwhile is left out. It is the
    entry's own id that must still wait (two adds within one second have the same `added`); a batch entry
    without an id (built by hand) is matched by its `added` time."""

    def go(rows):
        got = []
        for b in batch:
            row = find(rows, b["url"])
            if row is None or row.get("state") != WAITING:
                continue
            if (row.get("id") != b["id"]) if b.get("id") else (row.get("added") != b.get("added")):
                continue
            row.update(state=RUNNING, why="in the group being checked", taken=now())
            row.pop("not_before", None)
            got.append(b)
        return got

    return change(root, go)


def start_part(root: Path, urls: list[str]) -> list[str]:
    """The part of a split red group that is checked now (ORCH-1377): those of urls still running (not taken
    out meanwhile) lose their split mark in one step: from here on `queue remove` ends their group."""

    def go(rows):
        got = []
        started = now()  # the clock of the smaller group restarts (ORCH-914)
        for u in urls:
            row = find(rows, u)
            if row is not None and row.get("state") == RUNNING and not _left(row):
                row.pop("split", None)
                row["taken"] = started
                got.append(u)
        return got

    return change(root, go)


def waiting(root: Path) -> list[dict]:
    return [r for r in read(root) if r.get("state") == WAITING]


def _gave_up_file(root: Path) -> Path:
    return folder(root) / "runner.gave-up"


def set_gave_up(root: Path, on: bool) -> None:
    """Remember that the last runner stopped on a fault that stays (ORCH-2372); a runner that starts forgets it."""
    with contextlib.suppress(OSError):
        if on:
            _gave_up_file(root).touch()
        else:
            _gave_up_file(root).unlink(missing_ok=True)


def needs_runner(root: Path) -> bool:
    """Entries are in line (one left `running` by a dead runner too) and the last runner did not give up."""
    return not _gave_up_file(root).exists() and any(r.get("state") not in FINISHED for r in read(root))


# -- group branches that may still exist on GitHub ---------------------------------------------------------
def _groups_file(root: Path) -> Path:
    return folder(root) / "groups.json"


def _groups_doc(root: Path) -> dict:
    try:
        data = json.loads(_groups_file(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise Refused(f"The merge queue's group list is damaged: {_groups_file(root)}.") from None
    return data if isinstance(data, dict) else {}


def _write_groups(root: Path, doc: dict) -> None:
    _write_file(_groups_file(root), doc, ".groups-")


def _doc_rows(doc: dict, what: str) -> list[dict]:
    rows = doc.get(what)
    return [g for g in rows if isinstance(g, dict) and g.get("repo")] if isinstance(rows, list) else []


def _per_base(doc: dict, what: str) -> list[dict]:
    return [g for g in _doc_rows(doc, what) if "base" in g]


def groups(root: Path) -> list[dict]:
    """[{repo, branch, url, closed}]: group branches not cleaned up yet (url None: no pull request seen)."""
    return [g for g in _doc_rows(_groups_doc(root), "groups") if g.get("branch")]


def red_memory(root: Path, what: str) -> list[dict]:
    """what = "red": [{repo, base, url, members, checks, tests}], the last red group of each base branch.
    what = "split": [{repo, base, parts}], the parts (lists of entries) of a red group still to check, the one
    being checked first."""
    return _per_base(_groups_doc(root), what)


def set_red_memory(root: Path, what: str, repo: str, base: str, fields: dict | None) -> None:
    """Replace (fields) or forget (None) what is remembered for one repository and base branch."""
    with locked(root):
        doc = _groups_doc(root)
        old = _per_base(doc, what)
        rows = [g for g in old if (g["repo"], g["base"]) != (repo, base)]
        if fields is not None:
            rows.append({"repo": repo, "base": base, **fields})
        elif len(rows) == len(old):
            return
        _write_groups(root, {**doc, what: rows})


def change_group(root: Path, repo: str, branch: str, **fields) -> None:
    """Add or update the record of one group branch; drop=True removes it."""
    with locked(root):
        doc, rows = _groups_doc(root), groups(root)
        row = next((g for g in rows if g["repo"] == repo and g["branch"] == branch), None)
        if fields.pop("drop", False):
            rows = [g for g in rows if g is not row]
        elif row is None:
            rows.append({"repo": repo, "branch": branch, "url": None, "closed": False, **fields})
        else:
            row.update(fields)
        _write_groups(root, {**doc, "groups": rows})


# -- a check that blocks the queue (ORCH-3947) ---------------------------------------------------------------
def _blocks_file(root: Path) -> Path:
    return folder(root) / "blocked.json"


def blocks(root: Path) -> list[dict]:
    """[{repo, base, checks, groups, since, retry_at}]: one per repository and base branch whose groups stopped
    after two groups in a row failed on the same check. A damaged file blocks nothing (it only pauses groups)."""
    try:
        data = json.loads(_blocks_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("blocks") if isinstance(data, dict) else None
    rows = rows if isinstance(rows, list) else []
    return [b for b in rows if isinstance(b, dict) and b.get("repo") and b.get("base") and b.get("checks")]


def set_block(root: Path, repo: str, base: str, block: dict | None) -> None:
    """Write (block) or clear (None) the block of one repository and base branch."""
    with locked(root):
        rows = [b for b in blocks(root) if (b["repo"], b["base"]) != (repo, base)]
        if block is not None:
            rows.append({**block, "repo": repo, "base": base})
        elif not _blocks_file(root).exists():
            return
        _write_file(_blocks_file(root), {"blocks": rows}, ".blocked-")
