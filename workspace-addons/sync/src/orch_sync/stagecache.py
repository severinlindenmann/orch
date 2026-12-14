"""ORCH-3868: the per-file stage cache, so an idle Backup tick starts no git.

After a pass that went through cleanly, this machine's run/sync/stage-cache.json keeps, per file the step stages
(every file under tickets/ and ticket-counter.json), its type, size, mtime_ns and inode plus the blob the pass
committed for it; and the same facts of the sync control files and of the few .git files a pass checks or moves
(HEAD, refs, config, hooks ...). A later timer tick that finds every one of them as it was has nothing to stage:
it writes its "nothing new" result without running git at all (in remote mode it asks the remote once for its tip,
the only way to know the other computer changed nothing).

Only a cache, never synced: unreadable, missing or different means a full pass, exactly as before. A pass whose
files changed while it ran, or a file changed within the last RACY_NS before the pass looked (a file system with
coarse times could hide a second change of the same size), leaves no cache, so the next tick does the full pass.
"""

import json
import os
import time
from pathlib import Path

from . import repo

FILE = "run/sync/stage-cache.json"
VERSION = 1
RACY_NS = 2_000_000_000  # 2 s: wider than the coarsest file times sync runs on (FAT's 2 s)
# what a person (or a resolve) writes that changes what the next stage does
CONTROL = (
    "run/sync/settings.json",
    "run/sync/address.json",
    "run/sync/left-out.json",
    "run/sync/allow-delete.json",
    "run/sync/renamed.json",
    "run/sync/delete-files.json",
    "run/sync/pending.json",
    "run/sync/look-again",
)
# the files of the state repository a pass checks (repo.check) or moves; any change means a full pass
GIT = (
    "HEAD",
    "config",
    "orch-state",
    "packed-refs",
    "refs/heads/orch-state",
    "refs/remotes/origin/orch-state",
    "refs/replace",
    "hooks",
    "info/attributes",
    "info/exclude",
    "commondir",
    "gitdir",
    "config.worktree",
    "objects/info/alternates",
    "info/grafts",
)


def _stat(p):
    try:
        s = os.lstat(p)
    except FileNotFoundError:
        return None
    return [s.st_mode, s.st_size, s.st_mtime_ns, s.st_ino]


def look(root):
    """What the files the step stages look like now: {"files", "control", "git", "at"}; None when it cannot tell
    (a link in the way, an unreadable folder): the step then does its full pass, which reports the problem."""
    try:
        work = repo.safe(root, "")
        files = {}
        for parent, dirs, names in os.walk(repo.safe(root, "tickets"), followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(parent) / d).is_symlink()]
            for name in names:
                p = Path(parent) / name
                files[p.relative_to(work).as_posix()] = _stat(p)
        files["ticket-counter.json"] = _stat(work / "ticket-counter.json")
        control = {name: _stat(repo.safe(root, name)) for name in CONTROL}
        gd = repo.safe(root, ".git")
        return {
            "files": files,
            "control": control,
            "git": {name: _stat(gd / name) for name in GIT},
            "at": time.time_ns(),
        }
    except (OSError, ValueError):
        return None


def _newest(seen):
    times = [s[2] for part in ("files", "control") for s in seen[part].values() if s]
    return max(times, default=0)


def save(root, before, head, blobs):
    """After a clean pass: keep `before` (what the pass staged) when nothing changed while it ran; else drop the
    cache. `blobs`: {path: blob} of what the pass committed. Never raises: it is only a cache."""
    from .step import encoded, write

    try:
        after = look(root)
        steady = (
            before is not None
            and after is not None
            and before["files"] == after["files"]
            and before["control"] == after["control"]
            and _newest(before) < before["at"] - RACY_NS
        )
        if not steady or not head:
            forget(root)
            return
        files = {p: [*s, blobs.get(p)] if s else None for p, s in before["files"].items()}
        write(
            root,
            FILE,
            encoded(
                {
                    "v": VERSION,
                    "head": head,
                    "files": files,
                    "control": before["control"],
                    "git": after["git"],  # after the pass's own commit and ref moves
                }
            ),
        )
    except Exception:  # noqa: BLE001 - only a cache: the next pass is a full one
        forget(root)


def forget(root):
    try:
        repo.safe(root, FILE).unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def _read(root):
    try:
        data = json.loads(repo.safe(root, FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) and data.get("v") == VERSION else None


def unchanged(root, seen):
    """The commit the last clean pass left when every staged file, control file and .git file is as it was then;
    else None."""
    cache = _read(root)
    if seen is None or cache is None or not isinstance(cache.get("head"), str):
        return None
    files = cache.get("files")
    if not isinstance(files, dict) or set(files) != set(seen["files"]):
        return None
    for path, now in seen["files"].items():
        was = files[path]
        if (was[:4] if isinstance(was, list) else was) != now:
            return None
    if cache.get("control") != seen["control"] or cache.get("git") != seen["git"]:
        return None
    return cache["head"]
