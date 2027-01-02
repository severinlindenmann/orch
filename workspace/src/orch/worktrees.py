"""Separate copies of the project folder: one git worktree per ticket, so two agents never change the
same files.

Words for people are "copy"; underneath it is `git worktree add`. What this module decides and guards:

* WHERE: <orch home>/worktrees/<first 8 of .orch/.local-id>/<ticket id>. The ticket id is checked against the
  ticket id pattern and the resolved path must stay inside <orch home>/worktrees/<ws8>/ (path_for). Copies are
  never inside the project, so the project's `git status` never shows them.
* WHAT git is asked: only argv lists, never a shell, always `-c core.longpaths=true` (Windows) and a timeout.
  The branch is `orch/<ticket>`. Done work is saved and brought back under the copies lock;
  deletion verifies ancestry independently of the recorded bring-back state.
* THE SPLIT STORE: the tracked `.orch/` of the project (tickets, config) is never written into a copy: the
  copy is checked out with `.orch` marked skip-worktree and left out of the working tree, so an agent's
  `git add -A` in the copy can never commit ticket JSON, and `git status` there stays clean. Every orch
  call of
  the agent goes to the workspace's own store (ORCH_ROOT, set by the spawn sites).
* WHO MAY START ONE: routing (route) runs under one workspace lock together with the claim of the run, so two
  starts at the same moment cannot both decide "the folder is free".
* THE SETUP COMMAND (`workflow.copy_setup`) comes only from the person's per-machine config
(config.copy_setup),
  never from a ticket, an agent or the workspace's committed files, and is split into words (no shell).

The registry (.orch/run/worktrees.json, local, gitignored) says which copies orch made: ticket -> {paths:
[{path, branch, base, sub}], created_at}. `sub` is the workspace's folder below the git top folder (""
when the
workspace is the top): the agent starts in <path>/<sub>. `<ws8>/.owner` holds the workspace folder, for
cleanup. The guarded keys/copies/ registry independently records full workspace ids and paths, signed as
a whole with a home-level key and checked against a separately guarded monotonic counter. Neither a
forged .owner nor an unsigned history entry can authorize orphan removal.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from orch import (
    adapters,
    addons,
    config,
    copy_places,
    diag,
    harness,
    history,
    runs,
    safegit,
    sharedfolder,
    tickets,
)
from orch import (
    home as orch_home,
)
from orch.errors import Refused

REGISTRY = Path(".orch") / "run" / "worktrees.json"
LOCK_ID = "_copies"  # runs.locked(root, LOCK_ID): the workspace-level "decide + create + claim" lock
LOCK_WAIT = 150.0  # a worktree of a big repo can take a while; the lock timeout must outlast GIT_ADD_TIMEOUT
GIT_TIMEOUT = 20
FSCK_TIMEOUT = 900  # the object check before a merge reads the whole history of both sides
GIT_ADD_TIMEOUT = 60
CREATE_BUDGET = 100.0  # all git time of one _create; LOCK_WAIT must stay above it
SETUP_TIMEOUT = 600
_TID = re.compile(r"t_[a-z0-9]{6,16}")
_WS8 = re.compile(r"[0-9a-f]{8}")
_SHA = re.compile(r"[0-9a-f]{40,64}")


# ---------------------------------------------------------------- git, as argv lists only


_ctx = threading.local()  # per thread: .deadline (end of this _create's git budget) and .root


def _git(
    args: list[str],
    cwd: Path,
    timeout: float = GIT_TIMEOUT,
    data: bytes | None = None,
    strip: bool = True,
    **kw,
):
    """safegit.run, the one way orch runs git here (no hooks, no filters, safe env, absolute git, timeout).
    Inside _create the timeout is also capped by what is left of the creation budget."""
    deadline = getattr(_ctx, "deadline", None)
    if deadline is not None:
        timeout = max(1.0, min(timeout, deadline - time.monotonic()))
    return safegit.run(args, cwd, timeout, data=data, strip=strip, root=getattr(_ctx, "root", None), **kw)


def _head_and_branch(cwd: Path, *refs: str, **kw) -> list[str] | None:
    """[the commit of each of `refs`, HEAD's commit, HEAD's branch ("" when detached)] in ONE git call. None
    when git does not answer all of it plainly: the caller then asks one by one, so what a missing or
    unreadable branch means is decided there."""
    rc, out, _ = _git(["rev-parse", *refs, "HEAD", "--symbolic-full-name", "HEAD"], cwd, read_only=True, **kw)
    got = out.splitlines()
    if rc or len(got) != len(refs) + 2 or not all(_SHA.fullmatch(c) for c in got[:-1]):
        return None
    if got[-1] == "HEAD":
        got[-1] = ""
    elif not got[-1].startswith("refs/heads/"):
        return None
    return got


@contextlib.contextmanager
def _one_look():
    """Where the project's git folder is does not change while the copies lock is held: it is read once
    (_top_of, _common_dir). Never what a commit, a branch or a file holds: that is read again each time."""
    before = getattr(_ctx, "places", None)
    if before is None:
        _ctx.places = {}
    try:
        yield
    finally:
        _ctx.places = before


# ---------------------------------------------------------------- where copies live


def _ws8(ws_id: str) -> str:
    if not isinstance(ws_id, str) or not addons.ID_RE.match(ws_id):
        raise Refused("This workspace has no usable id. Nothing was made.")
    return ws_id[:8]


def _copies_base(home: Path) -> Path:
    """addons.copies_base(home), refused when it is a link or lies inside (or holds) any orch home: a copy
    must never be under the folder every agent is denied (THE isolation invariant, see addons.copies_base)."""
    raw = addons.copies_base(home)
    if os.path.lexists(raw) and _is_link(raw):
        raise Refused("orch cannot use its copies folder (it is a link). Nothing was made.")
    base = raw.resolve()
    for h in {*addons.home_candidates(include_real=True), Path(home).resolve()}:
        if addons.names_clash(h, base):  # the agent's shell deny would match the copies path
            raise Refused("orch's copies folder would carry the name of its own folder. Nothing was made.")
        for a, b in ((base, h), (h, base)):
            if a == b or b in a.parents:
                raise Refused("orch's copies folder overlaps its own folder. Nothing was made.")
    return base


def path_for(ws_id: str, ticket: str, home: Path | None = None) -> Path:
    """<copies base>/<ws8>/<ticket> (addons.copies_base: a sibling of the orch home, never inside it).
    Refuses an odd workspace id or ticket id, and a result that is not inside <copies base>/<ws8>/ once
    resolved (a link in the way, a `..` that slipped through)."""
    if not isinstance(ticket, str) or not _TID.fullmatch(ticket):
        raise Refused(f"'{ticket}' is not a ticket id. Nothing was made.")
    ws8 = _ws8(ws_id)
    base = _copies_base(home or addons.home())
    folder = (base / ws8).resolve()
    p = folder / ticket
    try:
        p.resolve().relative_to(folder)
        folder.relative_to(base)
    except ValueError:
        raise Refused(f"The copy of {ticket} would be outside {base}. Nothing was made.") from None
    if p.resolve() == folder or ".." in p.parts:
        raise Refused(f"The copy of {ticket} would be outside {base}. Nothing was made.")
    return p


def copies_dir(root: Path) -> Path | None:
    """<copies base>/<ws8> of this workspace, or None when it has no id."""
    wid = addons.workspace_id(root)
    if not wid:
        return None
    try:
        return _copies_base(addons.home(root)) / wid[:8]
    except Refused:
        return None


def _check_copies_home(home: Path) -> None:
    """Reject an unguarded destination before creating any folders or lock files."""
    guarded = orch_home.guarded_home(home)
    if guarded.resolve() != home.resolve():
        raise Refused("The copies record is outside the guarded home.")


def _copies_key(home: Path, *, create: bool = False) -> bytes:
    """Account/home key, independent of workspace ids and path bindings; never in a copy."""
    _check_copies_home(home)
    orch_home.winacl.no_reparse(home)
    if create:
        home.mkdir(parents=True, exist_ok=True)
    orch_home._check_dir(home)
    d = home / "keys" / "copies"
    if create:
        orch_home._private_dir(d, home)
    else:
        orch_home._check_dir(d.parent)
        orch_home._check_dir(d)
    f = d / "identity.key"
    with orch_home._key_lock(d) if create else contextlib.nullcontext():
        try:
            raw = orch_home._read_guarded(f)
        except FileNotFoundError:
            if not create:
                raise
            orch_home._write_private(f, secrets.token_hex(32) + "\n")
            raw = orch_home._read_guarded(f)
    key = bytes.fromhex(raw.decode("ascii").strip())
    if len(key) != 32:
        raise Refused("The copies identity key is damaged.")
    return key


def _copies_mac(key: bytes, data: dict) -> str:
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return hmac.new(key, raw, hashlib.sha256).hexdigest()


def _copies_store(home: Path, key: bytes) -> tuple[int, dict]:
    """Read guarded state strictly. Only a never-created store may start at zero.

    Caller holds the home copies lock. A verified store one step ahead repairs an
    interrupted counter commit; all other mismatches fail closed.
    Callers must never turn invalid state into an empty registry for a write.
    """
    d = home / "keys" / "copies"
    try:
        raw = orch_home._read_guarded(d / "registry.json")
    except FileNotFoundError:
        if os.path.lexists(d / "counter"):
            raise Refused("The copies identity store is missing.") from None
        return 0, {}
    doc = json.loads(raw)
    counter = json.loads(orch_home._read_guarded(d / "counter"))
    if not isinstance(doc, dict):
        raise Refused("The copies identity store is damaged.")
    data = {k: doc.get(k) for k in ("version", "counter", "entries")}
    mac = doc.get("mac")
    if (
        data["version"] != "orch.copies/2"
        or type(counter) is not int
        or counter < 1
        or type(data["counter"]) is not int
        or data["counter"] not in (counter, counter + 1)
        or not isinstance(mac, str)
        or not re.fullmatch(r"[0-9a-f]{64}", mac)
        or not hmac.compare_digest(mac, _copies_mac(key, data))
        or not isinstance(data["entries"], dict)
    ):
        raise Refused("The copies identity store is damaged or out of date.")
    for ws8, entry in data["entries"].items():
        if (
            not _WS8.fullmatch(ws8)
            or not isinstance(entry, dict)
            or not isinstance(entry.get("main"), str)
            or not Path(entry["main"]).is_absolute()
            or not isinstance(entry.get("workspace_id"), str)
            or not addons.ID_RE.fullmatch(entry["workspace_id"])
            or entry["workspace_id"][:8] != ws8
        ):
            raise Refused("The copies identity store has an invalid identity.")
    if data["counter"] == counter + 1:
        orch_home._write_private(d / "counter", str(data["counter"]) + "\n")
    return data["counter"], data["entries"]


def _save_copies_store(home: Path, key: bytes, counter: int, entries: dict) -> None:
    """Caller holds the home copies lock; guarded atomic replacements, counter last."""
    d = home / "keys" / "copies"
    data = {"version": "orch.copies/2", "counter": counter + 1, "entries": entries}
    doc = {**data, "mac": _copies_mac(key, data)}
    orch_home._write_private(d / "registry.json", json.dumps(doc) + "\n")
    orch_home._write_private(d / "counter", str(counter + 1) + "\n")


def _known_copies(base: Path) -> dict:
    """Only the current, whole-store authenticated mapping is deletion authority. `base` is a copies base;
    the store is in the orch home it belongs to (never in the copies base, which agents can write)."""
    try:
        home = addons.home_of_copies(base)
        if home is None:
            return {}
        key = _copies_key(home)
        with runs.locked(home / ".copies-state", "_known_copies"):
            return _copies_store(home, key)[1]
    except (OSError, ValueError, Refused):
        return {}


def _known_main(base: Path, ws8: str) -> str | None:
    entry = _known_copies(base).get(ws8)
    return entry["main"] if entry is not None else None


def _legacy_copies_entry(base: Path, ws8: str):
    """Untrusted migration hint only; never used by any deletion/listing reader."""
    path = base / ".known.json"
    if not os.path.lexists(path):
        return None
    try:
        if path.is_symlink():
            raise ValueError
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError
        if ws8 not in doc:
            return None
        if not isinstance(doc[ws8], str):
            raise ValueError
        return doc[ws8]
    except (OSError, ValueError):
        raise Refused("The legacy copies record cannot be migrated.") from None


def _write_copies_owner(folder: Path, main: str) -> None:
    """Anchor replacement to a no-follow directory fd; never write through an owner link."""
    if os.name != "posix":
        if _is_link(folder) or (folder / ".owner").is_symlink():
            raise Refused("orch cannot use that folder for copies.")
        runs._atomic(folder / ".owner", main + "\n")
        return
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temporary = ".owner-" + secrets.token_hex(16)
    try:
        # Refuse an existing link. Replacement itself never follows the destination,
        # even if another process swaps it after this open.
        try:
            owner = os.open(".owner", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            pass
        else:
            os.close(owner)
        fd = os.open(temporary, os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(main + "\n")
            os.replace(temporary, ".owner", src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=directory)
    finally:
        os.close(directory)


def _remember_copies(root: Path, folder: Path) -> None:
    wid = addons.workspace_id(root)
    if not wid or _ws8(wid) != folder.name:
        raise Refused("The copies folder does not match this workspace's id.")
    home = addons.home(root)
    if folder.parent.resolve() != _copies_base(home):
        raise Refused("The copies folder is not in orch's copies folder.")
    _check_copies_home(home)
    with runs.locked(home / ".copies-state", "_known_copies"):
        try:
            key = _copies_key(home, create=True)
            counter, known = _copies_store(home, key)
        except (OSError, ValueError) as e:
            raise Refused("The copies identity store cannot be read.") from e
        main = str(root.resolve())
        entry = known.get(folder.name)
        old = entry["main"] if entry is not None else None
        if entry is not None:
            if entry["workspace_id"] != wid:
                raise Refused("Another workspace uses the same copy folder.")
        else:
            owner = folder / ".owner"
            if os.path.lexists(owner):
                if (
                    owner.is_symlink()
                    or not owner.is_file()
                    or owner.read_text(encoding="utf-8").strip() != main
                ):
                    raise Refused("Another workspace uses the same copy folder.")
            elif folder.exists() and any(folder.iterdir()):
                raise Refused("The existing copies folder has no matching owner.")
            legacy = _legacy_copies_entry(folder.parent, folder.name)
            if legacy is not None and legacy != main:
                raise Refused("Another workspace uses the same copy folder.")
        if old is not None and old != main:
            _write_copies_owner(folder, main)
        known[folder.name] = {**(entry or {}), "main": main, "workspace_id": wid}
        _save_copies_store(home, key, counter, known)


_IDENTITY_HELP = (
    ' Its work stays on the branch {branch}; to get help, run: orch report problem "Apply changes is refused"'
)
IDENTITY_MISMATCH = {
    "no-record": "orch has no record of this copy, so it cannot apply its changes." + _IDENTITY_HELP,
    "workspace-id": "This copy was made for another workspace, so orch cannot apply its changes here."
    + _IDENTITY_HELP,
    "folder": "This project moved to another folder after the copy was made, so orch cannot apply it."
    + _IDENTITY_HELP,
}


def _identity_mismatch(entry: dict, wid: str | None, main: str) -> str | None:
    """Why the saved copies record does not fit this project (a key of IDENTITY_MISMATCH), or None."""
    if not entry:
        return "no-record"
    if entry.get("workspace_id") != wid:
        return "workspace-id"
    if entry.get("main") != main:
        return "folder"
    return None


def _copy_authority(root: Path, ticket: str, update=None) -> dict:
    """Ticket authority lives only in the guarded, authenticated machine store."""
    home = addons.home(root)
    with runs.locked(home / ".copies-state", "_known_copies"):
        key = _copies_key(home)
        counter, entries = _copies_store(home, key)
        wid = addons.workspace_id(root)
        entry = entries.get((wid or "")[:8], {})
        why = _identity_mismatch(entry, wid, str(root.resolve()))
        if why:
            # the reason goes to the debug log (a problem report shows it); the person gets plain words
            diag.log("copies.identity_mismatch", "warn", root=root, ticket=ticket, reason=why)
            raise Refused(IDENTITY_MISMATCH[why].format(branch=f"orch/{ticket}"))
        record = entry.setdefault("tickets", {}).setdefault(ticket, {})
        if update is not None:
            update(record)
            _save_copies_store(home, key, counter, entries)
        return dict(record)


def _known_gone(d: Path, known: dict | None = None) -> bool:
    """The marker agrees with a signed historical identity, and that workspace is gone. `known`: the store
    already read by a caller that holds the copies-state lock (so this does not take that lock again)."""
    try:
        if known is None:
            main = _known_main(d.parent, d.name)
        else:
            entry = known.get(d.name)
            main = entry["main"] if entry is not None else None
        if main is None:
            return False
        owner = d / ".owner"
        if owner.is_symlink() or owner.read_text(encoding="utf-8").strip() != main:
            return False
        if addons.workspace_id(Path(main)) is not None:
            return False
        return not os.path.lexists(main)
    except (OSError, ValueError, RuntimeError):
        return False


def _safe_sub(sub) -> bool:
    """`sub` (the workspace's folder below the git top): a plain relative path, no anchor, drive or `..`."""
    if sub in (None, ""):
        return True
    if not isinstance(sub, str) or "\0" in sub or len(sub) > 1000:
        return False
    p = PurePosixPath(sub.replace("\\", "/"))
    return not p.is_absolute() and ".." not in p.parts and not re.match(r"^[A-Za-z]:", sub)


def work_dir(entry: dict) -> Path:
    """Where the agent starts for a registry entry: the copy of the git top folder, plus `sub`. Refused if
    `sub`
    is not a plain relative path or the result resolves outside the copy (the registry is a local file other
    processes can write). NOTE for all readers of `ticket.work.folders`: it is a record for people (branch,
    base, sub, host); no code resolves a path from it. Paths come from path_for() and the registry only."""
    top = Path(entry["path"])
    if "project" in entry:  # a copy of one of several projects: the agent starts in the folder holding them
        if not _safe_project(entry["project"]) or top.name != entry["project"]:
            raise Refused("The saved folder of this copy is not usable.")
        return top.parent
    sub = entry.get("sub") or ""
    if not _safe_sub(sub):
        raise Refused("The saved folder of this copy is not usable.")
    out = top / sub if sub else top
    try:
        out.resolve().relative_to(top.resolve())
    except (ValueError, OSError, RuntimeError):
        raise Refused("The saved folder of this copy is not usable.") from None
    return out


# ---------------------------------------------------------------- registry (always under the lock)


def _registry_path(root: Path) -> Path:
    return root / REGISTRY


def registry(root: Path) -> dict:
    """{ticket: {paths: [{path, branch, base, sub}], created_at}}; anything malformed is left out."""
    try:
        doc = json.loads(_registry_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = doc.get("tickets") if isinstance(doc, dict) else None
    out: dict = {}
    for tid, v in (raw or {}).items():
        if not (isinstance(tid, str) and _TID.fullmatch(tid) and isinstance(v, dict)):
            continue
        paths = [
            p
            for p in (v.get("paths") or [])
            if isinstance(p, dict)
            and isinstance(p.get("path"), str)
            and isinstance(p.get("branch"), str)
            and _safe_sub(p.get("sub"))
            and ("project" not in p or _safe_project(p.get("project")))
        ]
        if paths:
            out[tid] = {"paths": paths, "created_at": v.get("created_at")}
    return out


def _save_registry(root: Path, reg: dict) -> None:
    runs._atomic(
        _registry_path(root),
        json.dumps({"schema": "orch.worktrees/1", "tickets": reg}, indent=2, ensure_ascii=False) + "\n",
    )


def count(root: Path, places: bool = False, spare: bool = False) -> int:
    """How many registered copy folders currently exist (not vanished registry paths). `places`: only those
    that take a place under workflow.copies_max. ORCH-6434: the copy of a closed ticket that is only kept
    (uncommitted changes) takes none, else closing a ticket would free no place. The copies made
    for a spare computer (`spare`) and the others each have their own places."""
    n = 0
    for ticket, v in registry(root).items():
        if places and any(e.get("spare") is True for e in v["paths"]) != spare:
            continue
        if places and copy_places.holds_none(root, ticket):
            continue
        if _is_multi(v["paths"]):  # one copy folder, however many projects it holds
            n += any(Path(e["path"]).is_dir() for e in v["paths"])  # an empty folder takes none
        else:
            n += sum(Path(e["path"]).is_dir() for e in v["paths"])
    return n


@contextlib.contextmanager
def start_lock(root: Path):
    """The workspace-level lock around "decide where this run works, make the copy, claim the run".
    Without it two
    starts at the same moment would both see a free folder. It is the run lock of the pseudo ticket
    `_copies`."""
    with runs.locked(root, LOCK_ID, wait=LOCK_WAIT):
        yield


def is_orch_copy(path: Path) -> bool:
    """True for a folder inside a copy orch made: under <copies base>/<ws8>/<ticket>, with `.owner`
    naming a workspace whose id starts with ws8 and whose registry lists that ticket's copy. (The agent
    adapters ask this before they mark such a folder trusted; the person's consent was for the workspace.)"""
    try:
        p = Path(path).resolve()
    except (OSError, RuntimeError):
        return False
    for base in addons.copies_candidates():
        try:
            parts = p.relative_to(base).parts
        except ValueError:
            continue
        if len(parts) < 2 or not _WS8.fullmatch(parts[0]) or not _TID.fullmatch(parts[1]):
            continue
        try:
            main = Path((base / parts[0] / ".owner").read_text(encoding="utf-8").strip())
            wid = addons.workspace_id(main)
            if not main.is_absolute() or not wid or wid[:8] != parts[0] or not (main / ".orch").is_dir():
                continue
            mine = (base / parts[0] / parts[1]).resolve()
            ent = registry(main).get(parts[1])
            if ent and any(
                Path(e["path"]).resolve() == mine
                or ("project" in e and Path(e["path"]).resolve() == mine / e["project"])
                for e in ent["paths"]
            ):
                return True
        except (OSError, ValueError, RuntimeError):
            continue
    return False


def _mine(root: Path, ticket: str, e: dict) -> bool:
    """This registry entry is THE copy of this ticket: its path is exactly path_for(this workspace, ticket)
    (resolved), it is there, and it is a copy orch made. A forged registry line cannot point ticket A at the
    copy of ticket B or of another workspace."""
    try:
        want = path_for(addons.workspace_id(root) or "", ticket, addons.home(root))
        p = Path(e["path"])
        if "project" in e:  # one project's copy inside the ticket's copy folder
            if not _safe_project(e["project"]):
                return False
            return p.resolve() == (want / e["project"]).resolve() and p.is_dir() and is_orch_copy(want)
        return p.resolve() == want.resolve() and p.is_dir() and is_orch_copy(p)
    except (Refused, OSError, RuntimeError, KeyError):
        return False


def workdir_for(root: Path, rec: dict | None, ticket: str | None = None) -> Path:
    """The folder a run works in: its record's `folder` when that is exactly THIS ticket's copy
    (path_for(workspace id, ticket), resolved, and a copy orch made), else the root. `ticket`: the run's real
    ticket id when the caller has it (preferred over the record's). A forged or synced record (another
    ticket's copy, another workspace's, an edited path) is ignored."""
    try:
        f = (rec or {}).get("folder")
        if not isinstance(f, str) or not f:
            return root
        p = Path(f).resolve()
        if p == root.resolve():
            return root
        tid = ticket if ticket is not None else (rec or {}).get("ticket")
        wid = addons.workspace_id(root)
        if not (isinstance(tid, str) and tid and wid):
            return root
        want = path_for(wid, tid, addons.home(root))
        if p == want.resolve() and p.is_dir() and is_orch_copy(p):
            return p
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError, Refused):
        pass
    return root


# ---------------------------------------------------------------- make one


LEGACY_MOVE_NOTE = (
    "This ticket's copy is still in orch's own folder and could not be moved out ({why}), so this works in "
    "your own folder. Close programs that use the copy, then start again."
)


def _move_legacy(root: Path, ticket: str) -> str | None:
    """Until 14 Nov 2026 copies lived in <orch home>/worktrees/<ws8>/<ticket>, inside the folder every agent
    is denied. With the start lock held and no run on the ticket, its copy is MOVED to path_for with
    `git worktree move` (every change, committed or not, goes along) and the registry is pointed there.
    Only the exact old path of THIS workspace's ticket, with a plain `.owner` naming this workspace.
    Idempotent: a move that happened but was not recorded (crash between git and the registry) is
    recognised from git's own list and recorded. None = nothing to do or moved; else why it stayed."""
    try:
        home = addons.home(root)
        wid = addons.workspace_id(root) or ""
        old = home.resolve() / "worktrees" / _ws8(wid) / ticket
        want = path_for(wid, ticket, home)
        reg = registry(root)
        hit = [
            e for e in (reg.get(ticket) or {"paths": []})["paths"] if os.path.abspath(e["path"]) == str(old)
        ]
        if not hit:
            return None
        top = _top_of(root)
        if top is None:
            return "git cannot reach the project"
        if not os.path.lexists(want) and not os.path.lexists(old):
            # gone from the disk: the entry moves to the new place as "registered but gone" (made again at
            # the next start, same branch); git forgets the missing folder so the branch can be checked out
            _git(["worktree", "prune"], top, filters=False)
        elif os.path.lexists(want):
            if os.path.lexists(old) or not _git_has_worktree(top, want, f"orch/{ticket}"):
                return "the new place is taken"
        else:
            if _is_link(old.parent.parent) or _is_link(old.parent) or _is_link(old) or not old.is_dir():
                return "the old copy is not a plain folder"
            if not _owned(root, old) or old.resolve() != old:
                return "the old copy belongs to another project"
            folder = want.parent
            _check_copies_home(home)
            folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.mkdir(exist_ok=True)
            _remember_copies(root, folder)
            if not (folder / ".owner").is_file():
                _write_copies_owner(folder, str(root.resolve()))
            rc, _, err = _git(["worktree", "move", str(old), str(want)], top, GIT_ADD_TIMEOUT)
            if rc != 0:
                why = (err or "").strip().splitlines()[-1:] or ["git refused"]
                _log(root, f"{ticket}: copy not moved out of orch's folder: {why[0][-200:]}")
                return why[0][-200:]
        for e in hit:
            e["path"] = str(want)
        _save_registry(root, reg)
        _log(root, f"{ticket}: copy moved out of orch's folder")
        if config.copy_setup(root):  # paths the setup wrote (a .venv's shebangs) still name the old place
            _log(root, f"{ticket}: the copy moved; run the setup again in it (paths made by it may be old)")
        with contextlib.suppress(OSError):  # the old <ws8> folder, once nothing else is in it
            if not any(n != ".owner" for n in os.listdir(old.parent)):
                (old.parent / ".owner").unlink()
                old.parent.rmdir()
        return None
    except (OSError, ValueError, RuntimeError, Refused) as e:
        return str(e) or "unknown"


def _git_lists(top: Path, path: Path) -> bool:
    """git's list of worktrees of `top` names `path`, whether the folder is there or not."""
    rc, out, _ = _git(["worktree", "list", "--porcelain"], top, read_only=True, filters=False)
    want = os.path.normcase(os.path.realpath(path))
    return rc == 0 and any(
        line.startswith("worktree ") and os.path.normcase(os.path.realpath(line[9:])) == want
        for line in out.splitlines()
    )


def _git_has_worktree(top: Path, path: Path, branch: str) -> bool:
    """git's own list has a worktree at exactly `path` on `branch`."""
    rc, out, _ = _git(["worktree", "list", "--porcelain"], top, read_only=True, filters=False)
    if rc != 0:
        return False
    want = os.path.normcase(os.path.realpath(path))
    for block in out.split("\n\n"):
        lines = block.splitlines()
        wt = [x[len("worktree ") :] for x in lines if x.startswith("worktree ")]
        if (
            wt
            and os.path.normcase(os.path.realpath(wt[0])) == want
            and f"branch refs/heads/{branch}" in lines
        ):
            return True
    return False


def _sweep_legacy(root: Path, top, deadline: float, notes: list[str]) -> None:
    """Every copy of this workspace still in the old place, with no run on it, moves out (see _move_legacy):
    done tickets are never started again, and only a copy in its new place is cleaned up."""
    for tid in sorted(registry(root)):
        if time.monotonic() > deadline:
            return
        if _alive_here(root, tid):
            continue
        why = _move_legacy(root, tid)
        if why:
            notes.append(f"{tid}: copy still in orch's own folder: {why}")


def _repo(root: Path) -> tuple[Path, str, str] | None:
    """(git top folder, the workspace's path below it, HEAD commit) or None: no git, no commit, or git
    unhappy."""
    rc, out, _ = _git(["rev-parse", "--show-toplevel", "HEAD^{commit}"], root, read_only=True, filters=False)
    folder, _, head = out.rpartition("\n")
    if rc != 0 or not folder or not _SHA.fullmatch(head):
        return None
    top = Path(folder.rstrip("\r")).resolve()  # git prints forward slashes, also on Windows
    try:
        rel = root.resolve().relative_to(top).as_posix()
    except ValueError:
        return None
    return top, ("" if rel == "." else rel), head


def _drop_partial(top: Path, dest: Path, branch: str, made_branch: bool, head: str | None = None) -> None:
    """A copy that did not get finished: take back exactly what this call made (this path, this branch).
    The branch goes only while it still points at the commit it was made from (`head`): a branch that
    holds anything else (it was there already, or got a commit meanwhile) is never deleted here."""
    # filters stay ON here: `remove` looks at file content (is it dirty?) and must not run a driver either
    _git(["worktree", "remove", "--force", str(dest)], top)
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)  # dest is the path_for() path we just made, nothing else
    _git(["worktree", "prune"], top, filters=False)
    if made_branch and head:
        rc, tip, _ = _git(
            ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], top, read_only=True, filters=False
        )
        if rc == 0 and tip == head:
            _git(["branch", "-D", branch], top, filters=False)


def _create(root: Path, ticket: str, start: str | None = None) -> tuple[dict | None, str]:
    """Make the copy of this ticket within CREATE_BUDGET seconds of git time (see _create_inner)."""
    before = getattr(_ctx, "deadline", None)
    _ctx.deadline = time.monotonic() + CREATE_BUDGET
    try:
        with _scoped(root):
            return _create_inner(root, ticket, start)
    finally:
        _ctx.deadline = before


def _create_inner(root: Path, ticket: str, start: str | None = None) -> tuple[dict | None, str]:
    """Make the copy of this ticket (lock held by the caller). (registry entry, "") or (None, why).
    A workspace folder that is not a git project but holds git projects one folder down gets the
    several-projects copy instead (_create_multi)."""
    wid = addons.workspace_id(root, create=True)
    try:
        dest = path_for(wid or "", ticket, addons.home(root))
    except Refused as e:
        return None, str(e)
    repo = _repo(root)
    if repo is None:
        if safegit.hostile_history(root):
            return None, HISTORY_NOTE
        projects, why = _projects(root) if _not_git(root) else ([], "")
        if projects:
            return _create_multi(root, ticket, dest, projects)
        return None, why or "This folder is not a git project with at least one commit."
    top, rel, head = repo
    try:
        dest.resolve().relative_to(top)
        return None, "The copy would be inside the project."
    except ValueError:
        pass
    why = _copies_folder(root, dest)
    if why:
        return None, why
    # A copy somebody deleted by hand is still on git's list, and git then refuses to make it again ("a
    # missing but already registered worktree"): git forgets its missing folders first, folder there or not.
    # Only when this copy is on the list: a prune also forgets a person's own worktree on an unplugged drive.
    if _git_lists(top, dest):
        _git(["worktree", "prune"], top, filters=False)
    if dest.exists() or dest.is_symlink():
        return None, "That copy folder is already there."
    entry, why = _add_copy(root, ticket, top, rel, head, dest, bring_back=True, start=start)
    if entry is None:
        return None, why
    made_branch = entry.pop("_made", False)
    try:
        reg = registry(root)
        mine = reg.setdefault(ticket, {"paths": [], "created_at": tickets.now()})
        mine["paths"] = [p for p in mine["paths"] if p.get("path") != entry["path"]] + [entry]
        _save_registry(root, reg)
    except OSError as e:
        _drop_partial(top, dest, entry["branch"], made_branch, entry["base"])
        return None, f"orch cannot write its list of copies: {e}"
    return entry, ""


def _copies_folder(root: Path, dest: Path) -> str:
    """<copies base>/<ws8> for `dest`, with `.owner` naming this workspace: "" or why it cannot be used."""
    folder = dest.parent
    owner = folder / ".owner"
    try:
        _check_copies_home(addons.home(root))
        folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.mkdir(exist_ok=True)
        _remember_copies(root, folder)
        if owner.is_symlink():
            return "orch cannot use that folder for copies."
        if owner.is_file():
            if owner.read_text(encoding="utf-8").strip() != str(root.resolve()):
                return "Another workspace uses the same copy folder."
        else:
            _write_copies_owner(folder, str(root.resolve()))
    except OSError as e:
        # the copies folder is a sibling of the orch folder: when that parent is not writable (the folder is a
        # mount point, or ORCH_HOME=/x) there is nowhere to put copies; say so in plain words
        return (
            f"orch cannot make its copies folder next to {addons.home(root).parent} "
            f"({e.strerror or type(e).__name__}). Put orch's folder in a place you can write beside."
        )
    except Refused as e:
        return f"orch cannot make the copy folder: {e}"
    return ""


def _add_copy(
    root: Path,
    ticket: str,
    top: Path,
    rel: str,
    head: str,
    dest: Path,
    bring_back: bool,
    start: str | None = None,
) -> tuple[dict | None, str]:
    """`git worktree add` of the project at `top` into `dest` on branch orch/<ticket>, filled without the
    project's tracked .orch. `bring_back`: the work goes back by orch's merge on Done, so the branch it goes
    back to and the commit it starts from are recorded (signed) first, and the project must be on a branch.
    (entry, "") with `_made` (this call made the branch) for the caller to pop, or (None, why); a failure
    takes back what this call made. `start`: the commit a new branch starts at instead of `head` (a branch
    that is there already stays as it is)."""
    branch = f"orch/{ticket}"
    if not os.path.lexists(dest) and _git_has_worktree(top, dest, branch):
        _git(["worktree", "remove", "--force", str(dest)], top)  # ORCH-6825: git's note of a gone copy
    rc, _, _ = _git(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], top, read_only=True, filters=False
    )
    if rc not in (0, 1):  # a timeout or a git that failed is not "no branch": never start a new round on it
        return None, "git could not read the copy's branch; try again"
    made_branch = rc == 1
    shared = head  # recorded for the bring-back, which needs a commit the project has
    if made_branch and start:
        rc, shared, _ = _git(["merge-base", head, start], top, read_only=True)
        if rc != 0:
            return None, "your project's folder and origin share no history"
        head = start
    if bring_back:
        # The branch the work goes back to and the commit it starts from are recorded (guarded store) BEFORE
        # anything is made: a detached HEAD or an unusable store is a plain reason, never a half-made copy.
        rc, origin, _ = _git(["symbolic-ref", "-q", "HEAD"], top, read_only=True, filters=False)
        if rc != 0 or not origin.startswith("refs/heads/"):
            return None, "Your project is not on a branch right now: switch to a branch first."

        def record(r):
            if made_branch:
                r.clear()  # a new branch starts a new round: nothing of an earlier one applies
            r.setdefault("origin_branch", origin)
            r.setdefault("base", shared)

        try:
            _copy_authority(root, ticket, record)
        except (OSError, ValueError, Refused) as e:
            return None, f"orch cannot record the copy: {e}"
    add = [
        "worktree",
        "add",
        "--no-checkout",
    ]  # no checkout: the project's tracked .orch must never land in it
    add += ["-b", branch, str(dest), head] if made_branch else [str(dest), branch]
    rc, _, err = _git(add, top, GIT_ADD_TIMEOUT, filters=False)
    if rc != 0:
        _drop_partial(top, dest, branch, made_branch, head)
        return None, f"git could not make the copy: {err.splitlines()[-1] if err else 'unknown error'}"
    steps = [
        (["read-tree", "HEAD"], None),
        # skip-worktree on every tracked file of .orch: git leaves them out of status, add -A and commit -a
        (["update-index", "--skip-worktree", "-z", "--stdin"], "ls"),
        (["checkout-index", "-a", "-f", "-u"], None),  # skipped paths are not written
    ]
    for argv, how in steps:
        data = None
        if how == "ls":
            pathspec = f"{rel}/.orch" if rel else ".orch"
            rc, listed, err = _git(
                ["--literal-pathspecs", "ls-files", "-z", "--", pathspec],
                dest,
                strip=False,
                read_only=True,
                filters=False,
            )
            if rc != 0:
                break
            if not listed:
                continue
            data = listed.encode("utf-8", "surrogateescape")
        # filters stay ON for every step, read-tree and update-index too
        rc, _, err = _git(argv, dest, GIT_ADD_TIMEOUT, data)
        if rc != 0:
            break
    if rc != 0:
        _drop_partial(top, dest, branch, made_branch, head)
        return None, f"git could not fill the copy: {err.splitlines()[-1] if err else 'unknown error'}"
    start = dest / rel if rel else dest
    start.mkdir(parents=True, exist_ok=True)
    return {"path": str(dest), "branch": branch, "base": head, "sub": rel, "_made": made_branch}, ""


# ---------------------------------------------------------------- a folder that holds several git projects
#
# The workspace folder is not a git project, but git projects sit one folder down (ORCH Development: the code
# and a dev kit side by side). The ticket's copy folder (path_for) is then a plain folder orch makes, with one
# copy per project inside it under the project's own folder name, each on branch orch/<ticket> from the
# project's current commit. The agent starts in the copy folder. The workspace's other top-level entries
# (instruction files, the agent tools' settings, skills) are links to the workspace's own, so the agent reads
# the same instructions as in the workspace; orch writes its own local instruction file there.
# The work is handed over with a pull request: orch never merges these copies back (no review tip, no
# person's go-ahead card, no bring-back). A project copy goes only when nothing is lost: see _remove_multi.

MULTI_MAX = 12  # projects in one copy folder: more is not a workspace of a few projects side by side
_PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _safe_project(name) -> bool:
    return isinstance(name, str) and bool(_PROJECT.fullmatch(name)) and name not in (".", "..")


def _is_multi(paths: list[dict] | None) -> bool:
    """The registry lines of a ticket are a several-projects copy (every line names its project)."""
    return bool(paths) and all(_safe_project(e.get("project")) for e in paths)


def _multi_ticket(root: Path, ticket: str) -> bool:
    return _is_multi((registry(root).get(ticket) or {}).get("paths"))


def _not_git(root: Path) -> bool:
    """git itself says this folder is in no git project (a timeout, a git failure or a repository without a
    commit is NOT that: a workspace that is a git project never gets the several-projects copy)."""
    rc, _, err = _git(["rev-parse", "--is-inside-work-tree"], root, read_only=True, filters=False)
    return rc not in (0, 124, 125, 127) and "not a git repository" in err.lower()


def _has_git(d: Path) -> bool:
    return os.path.lexists(d / ".git")


def _projects(root: Path) -> tuple[list[tuple[str, Path, str]], str]:
    """The git projects one folder down from a workspace folder that is not one: [(name, top, HEAD)], sorted
    by name, and why there are none. A folder counts when it is the top of its own git project with a commit
    (not a link, not hidden, a plain name); one with a shallow or shared history is left out."""
    out: list[tuple[str, Path, str]] = []
    try:
        names = sorted(e.name for e in os.scandir(root) if e.is_dir(follow_symlinks=False))
    except OSError:
        return [], ""
    for name in names:
        d = root / name
        if not _safe_project(name) or name.startswith(".") or _is_link(d):
            continue
        dot = d / ".git"
        if dot.is_symlink() or not dot.is_dir():  # a .git file is a submodule or another worktree
            continue
        if safegit.hostile_history(d):
            continue
        repo = _repo(d)
        if repo is None or repo[1] != "" or repo[0] != d.resolve():
            continue
        out.append((name, repo[0], repo[2]))
    if len(out) > MULTI_MAX:
        return (
            [],
            f"This folder holds more than {MULTI_MAX} git projects: separate copies are not made for it.",
        )
    return out, ""


def _create_multi(
    root: Path, ticket: str, dest: Path, projects: list[tuple[str, Path, str]]
) -> tuple[dict | None, str]:
    """The copy folder of a ticket in a workspace that holds several git projects: one copy of each project
    in it. (first entry, "") or (None, why); a failure takes back everything this call made."""
    for _, top, _ in projects:
        try:
            dest.resolve().relative_to(top)
            return None, "The copy would be inside the project."
        except ValueError:
            pass
    why = _copies_folder(root, dest)
    if why:
        return None, why
    if os.path.lexists(dest):
        for name, top, _ in projects:
            if not os.path.lexists(dest / name):
                _git(["worktree", "prune"], top, filters=False)
        return None, "That copy folder is already there."
    try:
        dest.mkdir(mode=0o700)
    except OSError as e:
        return None, f"orch cannot make the copy folder: {e.strerror or type(e).__name__}"
    made: list[tuple[Path, dict, bool]] = []

    def undo() -> None:
        for top, e, mb in made:
            _drop_partial(top, Path(e["path"]), e["branch"], mb, e["base"])
        rmtree_nofollow(dest)  # the folder this call made: only its own copies and nothing else were in it

    for name, top, head in projects:
        entry, why = _add_copy(root, ticket, top, "", head, dest / name, bring_back=False)
        if entry is None:
            undo()
            return None, f"{name}: {why}"
        mb = entry.pop("_made", False)
        entry["project"] = name
        made.append((top, entry, mb))
    entries = [e for _, e, _ in made]
    try:
        reg = registry(root)
        reg[ticket] = {
            "paths": entries,
            "created_at": (reg.get(ticket) or {}).get("created_at") or tickets.now(),
        }
        _save_registry(root, reg)
    except OSError as e:
        undo()
        return None, f"orch cannot write its list of copies: {e}"
    return entries[0], ""


def several_projects(root: Path) -> list[str]:
    """ORCH-3008: the names of the git projects one folder down when the workspace folder is not a git project
    itself but holds some (the several-projects workspace), else []."""
    try:
        if _repo(root) is not None or safegit.hostile_history(root) or not _not_git(root):
            return []
        return [name for name, _, _ in _projects(root)[0]]
    except (OSError, Refused):
        return []


def copies_possible(root: Path) -> bool:
    """ORCH-3405: True when a helper can get its own copy here: the folder is a git project with a commit, or
    git projects sit one folder down. False: every helper works in the folder itself (Settings says so).
    No `.git` in the folder, above it or one folder down: False without starting git."""
    try:
        here = root.resolve()
        if not any((d / ".git").exists() for d in (here, *here.parents)) and not any(
            e.is_dir(follow_symlinks=False) and (Path(e.path) / ".git").is_dir() for e in os.scandir(here)
        ):
            return False
        return _repo(root) is not None or bool(several_projects(root))
    except (OSError, Refused):
        return False


def _had_project_copy(root: Path, ticket: str) -> bool:
    """ORCH-5252: the ticket's record names a project copy made before, so a lone helper gets it back. The
    record is for people and an agent can write it: it only decides whether the ticket gets its own copy."""
    try:
        folders = (tickets.load(root, ticket).get("work") or {}).get("folders") or []
        return any(isinstance(f, dict) and f.get("project") for f in folders)
    except (OSError, ValueError, AttributeError, TypeError, Refused):
        return False


def _group(root: Path, ticket: str) -> tuple[Path | None, str]:
    """The copy folder of `ticket` in a several-projects workspace, made empty when it is not there (lock held
    by the caller): (folder, "") or (None, why)."""
    wid = addons.workspace_id(root, create=True)
    try:
        dest = path_for(wid or "", ticket, addons.home(root))
    except Refused as e:
        return None, str(e)
    why = _copies_folder(root, dest)
    if why:
        return None, why
    if os.path.lexists(dest) and _is_link(dest):
        return None, "orch cannot use that copy folder (it is a link)."
    try:
        dest.mkdir(mode=0o700, exist_ok=True)
    except OSError as e:
        return None, f"orch cannot make the copy folder: {e.strerror or type(e).__name__}"
    if not dest.is_dir():
        return None, "That copy folder is not a folder."
    return dest, ""


def group_for(root: Path, ticket: str) -> Path | None:
    """ORCH-3008: the copy folder of `ticket` when the ticket's run works in a several-projects workspace and
    the folder is there: exactly path_for(this workspace, ticket), a real folder (no link), in this
    workspace's copies folder. Else None. Read only."""
    try:
        if not _TID.fullmatch(ticket or "") or not addons.workspace_id(root):
            return None
        want = _want(root, ticket)  # no git call before the folder is known to be there (every start asks)
        if want is None or not os.path.lexists(want) or _is_link(want) or not want.is_dir():
            return None
        if not _owned(root, want) or _holds_workspace(root, want):
            return None
        with _scoped(root):
            return want if several_projects(root) else None
    except (OSError, RuntimeError):
        return None


def _register_copy(root: Path, ticket: str, project: str, entry: dict) -> None:
    entry["project"] = project
    from orch import sandbox_copies

    if note := sandbox_copies._note_name(root / project, Path(entry["path"])):
        entry["note"] = note  # for sandbox_copies.mend_notes
    reg = registry(root)
    mine = reg.setdefault(ticket, {"paths": [], "created_at": tickets.now()})
    mine["paths"] = [p for p in mine["paths"] if p.get("project") != project] + [entry]
    _save_registry(root, reg)


def make_project_copy(
    root: Path, ticket: str, project: str, spare: bool = False, start: str | None = None
) -> tuple[Path, bool, list[str]]:
    """ORCH-3008 `orch copy make`: the ticket's copy of one project of a several-projects workspace, made when
    it is not there: (its folder, made now, notes of the setup command). Refused with a plain reason
    otherwise. A new copy counts against workflow.copies_max; an existing one is found with copies off.
    `spare`: for a helper on a spare computer (sandbox_copies._copy_due). `start`: see _add_copy. Without
    `spare` a new copy starts from origin's newest version (copy_start); a spare computer brings its own."""
    from orch import copy_start, sandbox_copies, sandbox_door

    if sandbox_door.inside():
        return sandbox_copies._make_inside(root, ticket, project)
    said: list[str] = []
    if not spare:
        there, start, said = copy_start.before(root, ticket, project)
        if there:
            return there, False, []
    with _scoped(root), start_lock(root):
        dest, top, head = sandbox_copies._copy_due(root, ticket, project, spare=spare)
        if top is None:
            return dest, False, []
        if start and not spare:
            said += copy_start.catch_up(top, project, ticket, dest, start)
        entry, why = _add_copy(root, ticket, top, "", head, dest, bring_back=False, start=start)
        if entry is None:
            raise Refused(f"{project}: {why}")
        made = entry.pop("_made", False)
        if spare:
            entry["spare"] = True
        try:
            _register_copy(root, ticket, project, entry)
        except OSError as e:
            _drop_partial(top, dest, entry["branch"], made, entry["base"])
            raise Refused(f"orch cannot write its list of copies: {e}") from None
    with contextlib.suppress(Exception):  # a failed write must not undo the copy
        _record_on_ticket(root, ticket, entry)
    with _scoped(root):  # the person's setup command, in the new project copy (outside the lock: slow)
        notes = _setup(root, ticket, {"path": str(dest), "sub": ""})
    return dest, True, said + notes


def _own_names(root: Path) -> set[str]:
    """Top-level names orch writes into a copy itself: the local instruction files and their harness folder.
    These are never links to the workspace's own (the workspace's file imports the workspace's harness)."""
    from orch import skills

    names = {harness.COPY_HARNESS}
    for n in skills.detected_agents(root):
        for fn in (adapters.load(n).get("files") or {}).get("instructions_link") or {}:
            names.add(PurePosixPath(fn).parts[0])
    return names


_IMPORT_LINE = re.compile(r"^[ \t]*@(\S+)[ \t]*$", re.M)


def _rule_names(root: Path) -> list[str]:
    """The workspace's own top-level instruction files (adapters.GUIDE_FILES) and the top-level files they
    import (`@RULES.md`): plain files, never links. A copy folder gets them as files of its own, not as links:
    an import whose real path is outside the folder the tool runs in is an external import to the agent tool
    (a live run asks whether to allow it and hangs there; an unattended run drops the import silently)."""
    names: list[str] = []

    def plain(name: str) -> bool:
        p = root / name
        return not _is_link(p) and p.is_file()

    todo = [n for n in adapters.GUIDE_FILES if plain(n)]
    while todo:
        name = todo.pop(0)
        if name in names:
            continue
        names.append(name)
        try:
            text = (root / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for imp in _IMPORT_LINE.findall(text):
            one = len(PurePosixPath(imp).parts) == 1 and "\\" not in imp
            if one and not imp.startswith((".", "~")) and plain(imp) and imp not in names:
                todo.append(imp)
    return names


def _copy_rules(root: Path, group: Path, names: list[str]) -> list[str]:
    """The workspace's instruction files as plain files in the copy folder, written again at each start (the
    workspace's text wins). A link orch made there before is replaced, its target untouched; anything else
    in the way is kept. Returns notes in plain words."""
    notes: list[str] = []
    for name in names:
        here = group / name
        try:
            there = os.path.lexists(here)
            if there and _is_link(here) and not (here.is_symlink() and os.readlink(here) == str(root / name)):
                notes.append(f"{name} in the copy is a link orch did not make; it was left as it is")
                continue
            text = (root / name).read_text(encoding="utf-8")
            same = there and not here.is_symlink() and here.is_file()
            if same and here.read_text(encoding="utf-8") == text:
                continue
            harness.write_text(here, text, replace_link=True)
        except (OSError, UnicodeError, Refused) as e:
            notes.append(f"{name} could not be put in the copy ({getattr(e, 'strerror', None) or e})")
    return notes


def _link_workspace(root: Path, group: Path, projects: set[str]) -> tuple[set[str], list[str]]:
    """Links in the copy folder to the workspace's other top-level entries (the agent tools' settings and
    skills, shared files), made once and kept: (names that are links to the workspace, notes). Never the
    projects (they are copies), the store, git, or what orch writes itself; nothing that is already there is
    replaced. The instruction files are plain files of their own (_copy_rules), written at each start."""
    rules = _rule_names(root)
    skip = projects | _own_names(root) | set(rules) | {".orch", ".git", TRASH}
    linked: set[str] = set()
    notes: list[str] = _copy_rules(root, group, rules)
    try:
        names = sorted(e.name for e in os.scandir(root))
    except OSError:
        return linked, notes
    for name in names:
        here = group / name
        target = root / name
        if name in skip or (target.is_dir() and _has_git(target)):  # a project is never linked in
            continue
        if os.path.lexists(here):
            if _is_link(here) and os.readlink(here) == str(target):
                linked.add(name)
            continue
        try:
            os.symlink(target, here, target_is_directory=target.is_dir())
            linked.add(name)
        except OSError as e:
            notes.append(f"{name} could not be linked into the copy ({e.strerror or type(e).__name__})")
    return linked, notes


def _copy_note(ticket: str, names: list[str]) -> str:
    listed = ", ".join(names)
    return (
        "\n\n## This separate copy\n"
        f"This folder is a separate copy for ticket {ticket}. The folders {listed} are copies of the "
        f"workspace's git projects, each on its own branch orch/{ticket}, made from the project's commit "
        "when the copy was made. Change project files only here, never in the workspace's own projects. "
        "orch does not bring this work back by itself: hand it over with a pull request. When the ticket is "
        "closed, orch removes a project's copy only when everything in it is committed and its commits are "
        "on another branch too (pushed or merged).\n"
    )


def _write_copy_note(group: Path, ticket: str, names: list[str]) -> None:
    """The copy's own instruction file (written from the workspace's at each start) says where the projects
    are and how the work goes back."""
    f = group / harness.COPY_HARNESS / "AGENTS.orch.md"
    if _is_link(f.parent) or _is_link(f) or not f.is_file():
        return
    note = _copy_note(ticket, names)
    text = f.read_text(encoding="utf-8")
    if note not in text:
        harness.write_text(f, text.rstrip("\n") + note)


def create(root: Path, ticket: str, start: str | None = None) -> dict | None:
    """Make (or find) the copy of a ticket: the registry entry, or None when copies cannot be made here
    (no git,
    git missing, no commit, a folder in the way). The caller then works in the project folder."""
    with _scoped(root), start_lock(root):
        ent = (registry(root).get(ticket) or {"paths": []})["paths"]
        if ent and _mine(root, ticket, ent[0]):
            return ent[0]
        entry, why = _create(root, ticket, start)
        if entry is None:
            _note(root, ticket, why)
        return entry


# ---------------------------------------------------------------- files inside the copy, setup command


def _prepare_files(root: Path, entry: dict) -> list[str]:
    """Harness files in the copy: skill links, local instruction files (both point at the workspace's
    harness),
    and the excludes for them. Returns what could not be done, in plain words."""
    from orch import skills

    work = work_dir(entry)
    notes: list[str] = []
    if "project" in entry:  # the folder holding the copies of several projects: no git of its own
        names = [e["project"] for e in (registry(root).get(_ticket_of(work)) or {}).get("paths") or []]
        names = [n for n in names if _safe_project(n)] or [entry["project"]]
        linked, more = _link_workspace(root, work, set(names))
        notes += more
        try:
            skills.apply_copy_files(root, work, linked=linked)
        except Refused as e:
            notes.append(f"Some orch files could not be put in the copy: {e}")
        with contextlib.suppress(OSError, Refused):
            _write_copy_note(work, _ticket_of(work), names)
        return notes
    try:
        harness.protect_local(
            root, skills._exclude_lines(root)
        )  # the shared .git/info/exclude covers the copy
        skills.apply_copy_files(root, work)
    except Refused as e:
        notes.append(f"Some orch files could not be put in the copy: {e}")
    return notes


def _ticket_of(group: Path) -> str:
    """The ticket id a copy folder is named after (path_for: <copies base>/<ws8>/<ticket>)."""
    return group.name


def _setup(root: Path, ticket: str, entry: dict, boxed: bool = False) -> list[str]:
    """The person's own setup command, once per new copy, in the copy. Failure is a warning, the copy
    stays."""
    cmd = config.copy_setup(root)  # per-machine config only: never ticket data, never the workspace's files
    if not cmd:
        return []
    from orch import sandbox

    # `boxed`: a helper in the sandbox made this copy, whatever the setting says by now
    if boxed or sandbox.limiting(
        root, ticket
    ):  # it runs the project's own scripts, which a helper may have written
        return [f"The sandbox is on, so orch did not run the setup command. Run it in the copy first: {cmd}"]
    try:
        argv = adapters.split_command(cmd)
    except ValueError:
        return [f"The copy setup command could not be read ({cmd}). The copy is used as it is."]
    work = work_dir(entry)
    exe = None
    if argv:  # `./setup.sh` means the copy's file; a bare name is looked up on the PATH
        if os.sep in argv[0] or "/" in argv[0]:
            c = Path(argv[0]) if os.path.isabs(argv[0]) else work / argv[0]
            exe = str(c) if c.is_file() and os.access(c, os.X_OK) else None
        else:
            exe = safegit.find_exe(argv[0], safegit.avoid_for(work, root))  # same rules as git
    if not exe:
        return [
            f"The copy setup command '{argv[0] if argv else cmd}' was not found."
            " The copy is used as it is (on Windows only .exe programs are run, not .cmd or .bat)."
        ]
    argv[0] = exe
    log = root / ".orch" / "run" / "logs" / f"{ticket}-copy-setup.log"
    try:
        with runs.open_log(log) as out:
            out.write(f"$ {cmd}\n".encode())
            proc = subprocess.Popen(
                argv,
                cwd=work,
                env={k: v for k, v in runs._agent_environ(root).items() if not k.startswith("GIT_")},
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=os.name != "nt",
            )
            try:
                rc = proc.wait(timeout=SETUP_TIMEOUT)
            except subprocess.TimeoutExpired:
                runs.kill_tree(proc.pid)
                proc.wait()
                return [
                    f"Preparing the copy with '{cmd}' took longer than {SETUP_TIMEOUT // 60} minutes and was "
                    "stopped. The copy is used as it is."
                ]
    except OSError as e:
        return [f"Preparing the copy with '{cmd}' could not run: {e}. The copy is used as it is."]
    if rc != 0:
        return [
            f"Preparing the copy with '{cmd}' failed (exit code {rc}); see "
            f"{log.relative_to(root).as_posix()}."
        ]
    return []


def _note(root: Path, ticket: str, why: str, prefix: str = "no separate copy: ") -> None:
    """One line for whoever looks at the copy-setup log (why no copy was made, or what a copy is)."""
    if not why:
        return
    with contextlib.suppress(OSError, Refused):
        with runs.open_log(root / ".orch" / "run" / "logs" / f"{ticket}-copy-setup.log") as out:
            out.write(f"{prefix}{why}\n".encode())


def _record_on_ticket(root: Path, ticket: str, entry: dict) -> None:
    """The ticket remembers THAT it works in a copy: branch, base, sub and the machine (host). Never the local
    path (home folder, user name): that stays in the machine-local registry."""

    def fn(t: dict):
        work = t.setdefault("work", {})
        if not isinstance(work, dict):
            work = t["work"] = {}
        host = runs.host()
        folders = [
            f
            for f in work.get("folders") or []
            if isinstance(f, dict)
            and (f.get("branch"), f.get("host"), f.get("project"))
            != (entry["branch"], host, entry.get("project"))
        ]
        folders = [{k: v for k, v in f.items() if k != "path"} for f in folders]  # a legacy local path goes
        rec = {"branch": entry["branch"], "base": entry["base"], "sub": entry.get("sub") or "", "host": host}
        if "project" in entry:
            rec["project"] = entry["project"]
        work["folders"] = [rec, *folders]

    tickets.apply_op(root, ticket, fn, by=tickets.SYSTEM)


# ---------------------------------------------------------------- bring-back

BRING_BACK_TIMEOUT = None  # git is never killed in the middle of a merge (design fix 7)


APPROVAL_NEEDED = "These changes are not the ones you reviewed before marking this done: they need your OK"
NO_TIP = "none"  # --shown-tip value: the page showed no review tip
OBJECTS_BAD = "The stored history does not check out (an object differs from its id): a person needs to look"
NEW_CHANGES = "New changes arrived after you looked; approve them to bring them back"
CONFLICT_PENDING = "The helper has not finished resolving a conflict"
CRISS_CROSS = "bring it back by hand"
BASE_CHANGED = "Your project's history changed since the copy was made. A person needs to check it."
NAME_CLASH = "two file names differ only in upper and lower case: bring them back by hand"
STAGED = "you have staged changes in your folder: commit or unstage them first"
INTERRUPTED_BB = (
    "orch was stopped while bringing your work back. Check your folder (git status), "
    "then use Review and bring back."
)
MERGING = "a merge is in progress in your folder"
FILES_CHANGED = "The copy's files changed during the merge; nothing was merged"
UNVERIFIED = (
    "The work is already in your branch, but orch could not check that its files are right. Look at your "
    "project. If it is fine, use Review and bring back to check again. If not, move your project back to the "
    "commit before the merge (git reset), then bring it back again."
)
VERIFY_TIME = (
    "The work is already in your branch. Checking it takes longer; orch will check again on its own."
)
CHANGED = "your folder changed while saving - nothing was removed"
OVERLAP = "your folder has changes in the same places"
UPDATE = "your project changed in the same places; ask the helper to update"
UNREADABLE = "git could not read your folder"
HISTORY_NOTE = (
    "Your project's git history is a shallow or shared one (it has a shallow, alternates or grafts file): "
    "separate copies are not made for it."
)
MERGED_OUTSIDE = "the work is in your branch, but orch did not bring it back: check your folder"
FOREIGN = "a branch appeared that orch did not make: check it by hand"
SETTINGS = "a git setting changes how the merge works: bring it back by hand"
ODD_NAME = "a file name needs a careful look: bring it back by hand"
RUN_STATE = "the work changes orch's own run files: bring it back by hand"
RECOVER_SECONDS = 600  # an interrupted merge is undone only this soon after it started
# git settings that make `git merge` (or its checkout) differ from merge-tree's answer: only their defaults
MERGE_SETTINGS = r"^(merge\.(renames|directoryrenames|renormalize)|core\.sparsecheckout|submodule\.recurse)$"
MERGE_DEFAULTS = {
    "merge.renames": ("true",),
    "merge.directoryrenames": ("conflict",),
    "merge.renormalize": ("false",),
    "core.sparsecheckout": ("false",),
    "submodule.recurse": ("false",),
}
# The Need row shows text from THIS table only (by code); the free reason text is never displayed from the
# unsigned pending file. Unknown codes show the generic "waiting" text.
BRING_BACK_REASONS = {
    "approval": APPROVAL_NEEDED,
    "newer": NEW_CHANGES,
    "conflict": CONFLICT_PENDING,
    "manual": CRISS_CROSS,
    "base": BASE_CHANGED,
    "names": NAME_CLASH,
    "staged": STAGED,
    "interrupted": INTERRUPTED_BB,
    "controls": "Your work touches control files. A person has to review it before it is brought back.",
    "agent": "a helper is still working in the copy",
    "agent-folder": "a helper is still working in your folder",
    "not-copy": "git could not confirm this is your copy",
    "unreadable": "git could not read your folder",
    "journal": "the recovery record is not safe to use",
    "merging": "a merge is in progress in your folder",
    "busy": "a merge or another git operation is in progress in your folder",
    "changed": "your folder changed while saving - nothing was removed",
    "history": HISTORY_NOTE,
    "files": FILES_CHANGED,
    "objects": OBJECTS_BAD,
    "unverified": UNVERIFIED,
    "verify-time": VERIFY_TIME,
    "origin": "The original project branch was not recorded. A person needs to check it.",
    "branch": "your project is on another branch",
    "filename": "git could not read a changed filename",
    "overlap": "your folder has changes in the same places",
    "attributes": "files need special handling: bring them back by hand",
    "time": "saving needs more time; the next sweep will try again",
    "update": "your project changed in the same places; ask the helper to update",
    "more": "the helper added more changes while saving; nothing was removed",
    "outside": MERGED_OUTSIDE,
    "foreign": FOREIGN,
    "settings": SETTINGS,
    "oddname": ODD_NAME,
    "runstate": RUN_STATE,
    "waiting": "Your work is waiting to be brought back.",
}


def _reason_code(reason: str) -> str:
    if reason.startswith("Your work touches files that control"):
        return "controls"
    return next((k for k, v in BRING_BACK_REASONS.items() if v == reason), "waiting")


OPERATIONS = ("rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD")


def _operation_running(top: Path, markers: tuple[str, ...]) -> bool:
    """A git operation is in progress in `top`: one of its marker files is there (one git call for all)."""
    paths = _bb_read(top, ["rev-parse", *(w for m in markers for w in ("--git-path", m))]).splitlines()
    if len(paths) != len(markers):  # a folder name with a line break: one by one
        paths = [_bb_read(top, ["rev-parse", "--git-path", m]) for m in markers]
    return any((top / path).exists() for path in paths)


def _copy_conflict(want: Path) -> bool:
    if _operation_running(want, ("MERGE_HEAD", *OPERATIONS)):
        return True
    return bool(_bb_read(want, ["ls-files", "--unmerged", "-z"], strip=False))


def _known(key: tuple, read):
    """read(), kept for the rest of this bring-back (_ctx.preview). Only for answers that full commit ids
    decide by themselves (what two commits have in common, what differs between them)."""
    cache = getattr(_ctx, "preview", None)
    if cache is None or not all(_SHA.fullmatch(c) for c in key[2:]):
        return read()
    if key not in cache:
        cache[key] = read()
    return cache[key]


def _bases(top: Path, head: str, tip: str) -> list[str]:
    """The best common commits of `head` and `tip`: [] when they share none, [tip] when `tip` is in `head`."""

    def read():
        rc, out, err = _git(["merge-base", "--all", head, tip], top, read_only=True)
        if rc and err == safegit.HISTORY_REFUSAL:
            raise Refused(HISTORY_NOTE)
        if rc not in (0, 1):
            raise Refused("git could not read your folder" + (": " + err if err else ""))
        return out.splitlines() if rc == 0 else []

    return _known(("bases", str(top), head, tip), read)


def _preview(top: Path, tip: str, head: str | None = None) -> tuple[str | None, bool]:
    """(tree, clean): the tree a merge of `tip` into HEAD would write, from `merge-tree --write-tree`
    (git >= 2.38; nothing is written to the folder or the index). (None, False) when this git cannot tell.
    Criss-cross history (more than one merge base) is refused: the virtual base could revert files no
    single-base diff shows. Inside one bring-back the answer is computed once (_ctx.preview). `head`: the
    project's commit when the caller has read it."""
    head = head or _bb_read(top, ["rev-parse", "HEAD"])

    def read():
        bases = _bases(top, head, tip)
        if not bases:
            raise Refused("git could not read your folder")
        if len(bases) > 1:
            raise Refused(CRISS_CROSS)
        rc, out, _ = _git(["merge-tree", "--write-tree", head, tip], top, read_only=True)
        if rc in (0, 1) and out:
            tree = out.splitlines()[0]
            if not _SHA.fullmatch(tree):
                raise Refused(UNREADABLE)
            return tree, rc == 0
        if rc in (125, 129):  # an older git without --write-tree: the criss-cross refusal above stands
            return None, False
        raise Refused(UNREADABLE)

    return _known(("preview", str(top), head, tip), read)


def _safety_ranges(top: Path, tip: str, head: str | None = None) -> list[tuple[list[str], bool]]:
    """What the merge would really change, as diff ranges: `HEAD...tip` and HEAD against the tree the merge
    would write. Every safety check reads ALL ranges. Each range carries whether its added lines are real
    content (a conflicted merge-tree result contains markers git generated itself: only its paths count).
    None at all when `tip` is in the project already: a merge would change nothing."""
    head = head or _bb_read(top, ["rev-parse", "HEAD"])
    if _bases(top, head, tip) == [tip]:
        return []
    tree, clean = _preview(top, tip, head)
    ranges = [([f"{head}...{tip}"], True)]
    if tree:
        ranges.append(([head, tree], clean))
    return ranges


def _changes(top: Path, tip: str, head: str | None = None) -> list[tuple[list[str], str]]:
    """(modes before and after, path) of everything the merge would change, from all ranges."""
    head = head or _bb_read(top, ["rev-parse", "HEAD"])

    def read():
        found = []
        for revs, _ in _safety_ranges(top, tip, head):
            fields = _bb_read(top, ["diff", "--raw", "--no-renames", "-z", *revs], strip=False).split("\0")
            for meta, path in zip(fields[0::2], fields[1::2], strict=False):
                found.append(([m.lstrip(":") for m in meta.split()[:2]], path))
        return found

    return _known(("changes", str(top), head, tip), read)


def _touched(top: Path, tip: str, head: str | None = None) -> list[str]:
    """Every path the merge would change."""
    return sorted({path for _, path in _changes(top, tip, head)})


def _norm(p: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFC", p.replace("\\", "/")).casefold().rstrip("/")


def _prep(paths) -> tuple[set[str], set[str]]:
    """Normalised paths and all their parent folders, computed once (overlap checks stay linear)."""
    exact: set[str] = set()
    parents: set[str] = set()
    for p in paths:
        n = _norm(p)
        exact.add(n)
        parts = n.split("/")
        parents.update("/".join(parts[:i]) for i in range(1, len(parts)))
    return exact, parents


def _hits(prep: tuple[set[str], set[str]], name: str) -> bool:
    """`name` is one of the prepared paths, a folder above one, or inside one (case and NFC folded)."""
    exact, parents = prep
    n = _norm(name)
    if n in exact or n in parents:
        return True
    parts = n.split("/")
    return any("/".join(parts[:i]) in exact for i in range(1, len(parts)))


def _name_clash(touched: list[str], tracked) -> bool:
    """A touched path (or a folder above it) is spelled differently from a tracked one or another touched
    one but folds to the same name (case, NFC): on a case-insensitive disk the merge would write through to
    the other file."""
    spelled: dict[str, set[str]] = {}

    def prefixes(p):
        parts = p.replace("\\", "/").split("/")
        return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]

    for p in tracked:
        for s in prefixes(p):
            spelled.setdefault(_norm(s), set()).add(s)
    for p in touched:
        for s in prefixes(p):
            known = spelled.setdefault(_norm(s), set())
            if known and s not in known:
                return True
            known.add(s)
    return False


def _chunks(paths: list[str], limit: int = 16000):
    """Paths in groups whose command line stays short (Windows: about 32k characters in all)."""
    chunk: list[str] = []
    size = 0
    for p in paths:
        if chunk and size + len(p) + 1 > limit:
            yield chunk
            chunk, size = [], 0
        chunk.append(p)
        size += len(p) + 1
    if chunk:
        yield chunk


SPECIAL_ATTRIBUTES = ("filter", "eol", "working-tree-encoding", "ident", "merge")


def _special_attributes(top: Path, tip: str, touched: list[str]) -> bool:
    """Any touched path with a filter, eol, encoding, ident or merge attribute (work tree, index, and the
    tip's own .gitattributes where git >= 2.40 can read it)."""
    sources: list[list[str]] = [[], ["--cached"]]
    if safegit.version(top, getattr(_ctx, "root", None)) >= (2, 40):
        sources.append([f"--source={tip}"])
    for chunk in _chunks(touched):
        for source in sources:
            attrs = _bb_read(
                top,
                ["check-attr", "-z", *source, *SPECIAL_ATTRIBUTES, "--", *chunk],
                filters=False,
                strip=False,
            ).split("\0")
            if any(v not in ("unspecified", "unset", "") for v in attrs[2::3]):
                return True
    return False


def _blob_id(data: bytes, sha: str) -> str:
    return (hashlib.sha1 if len(sha) == 40 else hashlib.sha256)(b"blob %d\0" % len(data) + data).hexdigest()


def _crlf_checkout(top: Path) -> bool:
    """The project's git writes CRLF line ends on checkout: core.autocrlf=true, git for Windows' default.
    (core.eol=crlf alone converts nothing without a text attribute, and attributes are refused before a merge;
    autocrlf=input|false never writes CRLF.) Only then is a CRLF form of a blob what the folder holds."""
    rc, out, _ = _git(["config", "--get", "core.autocrlf"], top, read_only=True)
    return rc == 0 and out.strip().lower() == "true"


def _bytes_match_blob(data: bytes, sha: str, crlf: bool = False) -> bool:
    """`data` is the content of blob `sha`, or (`crlf`: core.autocrlf=true) EXACTLY what git's checkout
    makes of it: a blob without any CR, every LF turned into CRLF. A file with CRs added to some lines only,
    or any other CR, does not match (a partial conversion would change what a script means). The ONE
    comparison for every check of files against blob ids (before and after the merge)."""
    if _blob_id(data, sha) == sha:
        return True
    if not crlf or b"\r\n" not in data or b"\0" in data:  # (git never converts a binary file)
        return False
    blob = data.replace(b"\r\n", b"\n")
    return b"\r" not in blob and blob.replace(b"\n", b"\r\n") == data and _blob_id(blob, sha) == sha


def _index_mismatch(top: Path, touched: list[str]) -> bool:
    """The project's index (shared with every agent) is not trusted for the paths the merge writes: each
    touched entry must be a plain cached entry (no assume-unchanged, skip-worktree, unmerged) whose bytes
    on disk hash to the recorded blob. A forged index or stat cache that hides a person's edit is caught."""
    crlf = _crlf_checkout(top)
    for chunk in _chunks(touched):
        # "<tag> <mode> <blob> <stage>\t<path>"
        staged = _bb_read(
            top, ["--literal-pathspecs", "ls-files", "-v", "-s", "-z", "--", *chunk], strip=False
        )
        entries = [rec for rec in staged.split("\0") if rec]
        if any(not rec.startswith("H ") for rec in entries):
            return True
        for rec in entries:
            meta, _, path = rec[2:].partition("\t")
            fields = meta.split()
            if len(fields) != 3 or fields[2] != "0":
                return True
            mode, sha = fields[0], fields[1]
            if mode == "160000":
                continue  # a submodule link is a control path anyway
            p = top / path
            try:
                st = os.lstat(p)
                if mode == "120000":
                    if not p.is_symlink():
                        return True
                    data = os.readlink(p).encode("utf-8", "surrogateescape")
                elif not stat_is_file(st) or st.st_size > 8 * 1024 * 1024:
                    return True
                else:
                    data = p.read_bytes()
            except OSError:
                return True
            if not _bytes_match_blob(data, sha, crlf):
                return True
    return False


def _fold(path: str) -> tuple[list[str], bool]:
    """(the path's components as a file system may see them, odd). Odd: a character a file system may drop
    or treat specially (every format/control character, e.g. HFS+ ignores U+200B-200F, U+202A-202E,
    U+206A-206F, U+FEFF), an 8.3 short name (`~1`), a trailing dot or space, a `:` (a Windows stream)."""
    import unicodedata

    normalized = unicodedata.normalize("NFC", path.replace("\\", "/"))
    hidden = {c for c in normalized if unicodedata.category(c) in ("Cf", "Cc", "Zl", "Zp")}
    normalized = "".join(c for c in normalized if c not in hidden)
    parts = normalized.casefold().split("/")
    odd = bool(hidden) or any(re.search(r"~\d", p) or p.endswith((".", " ")) or ":" in p for p in parts)
    return parts, odd


def _hard_refusal(root: Path, top: Path, control: list[str]) -> str | None:
    """Control paths no approval lets through: an odd name (what lands on the disk may be another name:
    the overlap checks could not see what it overwrites) or orch's own run state (registry, run records,
    locks: git would overwrite the ignored files silently)."""
    run = _norm(_rel_posix(top, root / ".orch" / "run"))
    for p in control:
        if _fold(p)[1]:
            return ODD_NAME
        n = _norm(p)
        if n == run or n.startswith(run + "/"):
            return RUN_STATE
    return None


def _paths_differ(top: Path, base: str | None, tip: str) -> bool:
    """The project's files at the paths the branch changed are not exactly HEAD's (status, index flags,
    bytes): a branch ref moved over the work without the files is no merge."""
    if not base:
        return True
    out = _bb_read(top, ["diff", "--name-only", "--no-renames", "-z", base, tip], strip=False)
    names = [p for p in out.split("\0") if p]
    for chunk in _chunks(names):
        if _bb_read(top, ["--literal-pathspecs", "status", "--porcelain", "-z", "--", *chunk], strip=False):
            return True
    return _index_mismatch(top, names)


# Names (case-folded) at any depth that steer an agent tool, git or a package manager, or run by themselves.
CONTROL_NAMES = frozenset(
    {
        ".orch",
        ".git",
        ".gitattributes",
        ".gitmodules",
        ".gitignore",
        ".githooks",
        ".husky",
        ".agents",
        ".mcp.json",
        ".envrc",
        ".github",
        ".vscode",
        ".devcontainer",
        "agents.md",
        "agents.orch.md",
        ".cursor",
        ".windsurf",
        # other files agent tools, git helpers and package managers read and act on
        ".cursorrules",
        ".windsurfrules",
        ".clinerules",
        ".roo",
        ".continue",
        ".gemini",
        ".idea",
        ".pre-commit-config.yaml",
        "lefthook.yml",
        ".yarnrc.yml",
        ".npmrc",
        "mise.toml",
        ".tool-versions",
        *adapters.GUIDE_NAMES,
    }
)


def control_path(path: str) -> bool:
    """The path steers or runs something by itself, or its name is oddly spelled. The one list, for a copy
    that is brought back and for work from a spare computer (spare_ticket.runs_itself)."""
    parts, odd = _fold(path)
    return bool(
        odd or CONTROL_NAMES.intersection(parts) or any(p.startswith((".aider", ".env")) for p in parts)
    )


def _control_paths(top: Path, tip: str, head: str | None = None) -> list[str]:
    found = set()
    for modes, path in _changes(top, tip, head):
        if control_path(path) or any(m in ("120000", "160000") for m in modes):
            found.add(path)
    return sorted(found)


def _committed_conflict(top: Path, tip: str, head: str | None = None) -> bool:
    """Committed conflict markers: a `<<<<<<< ` line, a `=======` line and a `>>>>>>> ` line, in that order,
    among one file's added lines (a bare `=======` is a Markdown underline, not a conflict). git itself
    picks the few files with a `<<<<<<< ` line (-G); only their diffs are read, one file at a time."""
    head = head or _bb_read(top, ["rev-parse", "HEAD"])
    return _known(("conflict", str(top), head, tip), lambda: _conflict_markers(top, tip, head))


def _conflict_markers(top: Path, tip: str, head: str) -> bool:
    for revs, content in _safety_ranges(top, tip, head):
        if not content:
            continue
        found = _bb_read(
            top, ["diff", "--no-renames", "-a", "--name-only", "-z", "-G", "^<<<<<<< ", *revs], strip=False
        )
        for path in filter(None, found.split("\0")):
            diff = _bb_read(
                top,
                ["--literal-pathspecs", "diff", "--no-renames", "-a", "--unified=0", *revs, "--", path],
                strip=False,
            )
            state = 0
            for line in diff.splitlines():
                if line.startswith("diff --git "):
                    state = 0
                elif line.startswith("+<<<<<<< "):
                    state = 1
                elif state == 1 and line == "+=======":
                    state = 2
                elif state == 2 and line.startswith("+>>>>>>> "):
                    return True
    return False


def control_summary(paths: list[str]) -> str:
    return ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")


def approval_view(root: Path, ticket: str) -> tuple[str, str, list[str]]:
    """(target, tip, control paths). The target binds the tip, the count and a hash of the full sorted
    path list: approve:<ticket>:<sha>:<count>:<hash8>."""
    if not _TID.fullmatch(ticket):
        raise Refused("That is not a ticket id.")
    with _scoped(root):
        top = _top_of(root)
        if top is None:
            raise Refused("git could not read your folder")
        tip = _bb_read(top, ["rev-parse", "--verify", f"refs/heads/orch/{ticket}"])
        finished = False
        with contextlib.suppress(OSError, ValueError, Refused):
            finished = bool(_copy_authority(root, ticket).get("finished"))
        if finished:
            raise Refused(FOREIGN)  # nothing of this round is left to approve: never a one-click merge
        paths = sorted(_control_paths(top, tip))
        hard = _hard_refusal(root, top, paths)
        if hard:
            raise Refused(hard)
        digest = hashlib.sha256(json.dumps(paths, ensure_ascii=True).encode()).hexdigest()[:8]
        return f"approve:{ticket}:{tip}:{len(paths)}:{digest}", tip, paths


def change_counts(root: Path, tip: str) -> tuple[int, int] | None:
    """(commits, files) the bring-back of `tip` adds to the project: what the approval dialog shows next to
    the control paths (the tip in the target binds them). None when git cannot tell (shown as unknown)."""
    try:
        with _scoped(root):
            top = _top_of(root)
            if top is None:
                return None
            commits = int(_bb_read(top, ["rev-list", "--count", f"HEAD..{tip}"]))
            return commits, len(_touched(top, tip))
    except (OSError, ValueError, Refused):
        return None


def helpers_in_folder(root: Path, top: Path | None = None) -> list[str]:
    """The tickets whose helper session is open in the project folder itself (working or idle), oldest id
    first: a bring-back waits for them. The same folder however it is spelled (a link in the workspace
    path, case on Windows)."""
    here = {_real(root)} | ({_real(top)} if top is not None else set())
    out = []
    for record in sorted((runs.run_dir(root) / "tickets").glob("t_*.json")):
        rec = runs.read(root, record.stem)
        if (
            rec
            and runs.snapshot(root, rec=rec).held
            and _real(runs.workdir_for(root, rec, record.stem)) in here
        ):
            out.append(record.stem)
    return out


def already_back(root: Path, ticket: str) -> bool:
    """True when this ticket's work was brought back already (ORCH-2298: orch did it by itself between two
    tries) and nothing of it waits: the ticket says merged and its copy's own line of work is gone. Read
    only; anything unclear is False."""
    try:
        if not _TID.fullmatch(ticket):
            return False
        back = (tickets.load(root, ticket).get("work") or {}).get("bring_back") or {}
        if back.get("state") != "merged":
            return False
        with _scoped(root):
            top = _top_of(root)
            if top is None:
                return False
            ref = f"refs/heads/orch/{ticket}"
            return _git(["show-ref", "--verify", "--quiet", ref], top, read_only=True)[0] == 1
    except Exception:  # noqa: BLE001
        return False


def approval_target(root: Path, ticket: str) -> tuple[str, str, int]:
    target, tip, paths = approval_view(root, ticket)
    return target, tip, len(paths)


def approve_copy(root: Path, ticket: str, target: str) -> dict:
    """Caller has consumed a person proof for this exact target; recheck under lock. A copy made before the
    original branch and base were recorded gets them from this approval (the branch the project is on
    now). An interrupted attempt's record is cleared when no merge is in progress: every check runs again."""
    with _scoped(root), runs.locked(root, LOCK_ID, wait=LOCK_WAIT):
        current, tip, count = approval_target(root, ticket)
        if current != target:
            raise Refused("The copy changed after it was shown. Review it again.")
        if tickets.load(root, ticket).get("status") != "done":
            raise Refused("Mark this ticket done before bringing it back.")
        top = _top_of(root)
        if top is None:
            raise Refused(UNREADABLE)
        rc, branch, _ = _git(["symbolic-ref", "-q", "HEAD"], top, read_only=True)
        merging = _git(["rev-parse", "--verify", "-q", "MERGE_HEAD"], top, read_only=True)[0] == 0
        known = _copy_authority(root, ticket)
        if not known.get("origin_branch") and (rc != 0 or not branch.startswith("refs/heads/")):
            raise Refused("Switch your project to its branch first, then review again.")
        base = known.get("base") or _bb_read(top, ["merge-base", "HEAD", tip])

        def record(r):
            r.update(reviewed_tip=tip, reviewed_at=tickets.now(), controls_tip=tip)
            if not r.get("origin_branch"):
                r["origin_branch"] = branch
            if not r.get("base"):
                r["base"] = base
            j = r.get("journal")
            if isinstance(j, dict) and j.get("post_check"):
                # a merge whose check has not passed keeps its journal (ancestry never certifies it); the
                # person's approval is the explicit "look again": a failed verdict is checked once more
                r["journal"] = {**j, "post_check": "pending"}
            elif not merging:
                r.pop("journal", None)

        _copy_authority(root, ticket, record)
        result = _bring_back_locked(root, ticket)
    # The lock is released (not reentrant): a brought-back Done ticket's copy goes now; remove never raises.
    if isinstance(result, dict) and result.get("state") in ("merged", "none"):
        remove(root, ticket, wait=SWEEP_WAIT)
    return result


# What belongs to one review round in the signed record: a reopened ticket (it leaves Done) forgets all of
# it. origin_branch, base, the journal of a merge attempt and orch's own merge commit stay.
ROUND_KEYS = (
    "review_tip",
    "review_at",
    "review_void",
    "shown_stale",
    "done_shown",
    "done_seen",
    "reviewed_tip",
    "reviewed_at",
    "controls_tip",
    "finished",
)
# What one review (entering Review) records; any status change forgets it.
REVIEW_KEYS = ("review_tip", "review_at", "review_void", "shown_stale")


def _branch_tip(top: Path, ticket: str) -> str | None:
    rc, tip, _ = _git(["rev-parse", "--verify", "-q", f"refs/heads/orch/{ticket}"], top, read_only=True)
    return tip if rc == 0 and re.fullmatch(r"[0-9a-f]{40,64}", tip) else None


def _copy_holds_tip(root: Path, top: Path, ticket: str, tip: str) -> bool:
    """The copy (when there is one) holds exactly `tip`, committed: on its branch, nothing uncommitted or
    untracked, no git operation in progress. Nothing is saved here: a tip orch would have to make first is
    never what a person looked at."""
    want = _want(root, ticket)
    if want is None or not os.path.lexists(want):
        return True
    if _is_link(want) or not _owned(root, want) or not _is_our_worktree(top, want) or _copy_conflict(want):
        return False
    ref = f"refs/heads/orch/{ticket}"
    branch, head, _ = _copy_at(want, ref)
    return branch == ref and head == tip and _clean_status(want) is True


def _copy_at(want: Path, ref: str) -> tuple[str, str, str]:
    """(the copy's branch, its HEAD commit, the commit of `ref`); "" for what git does not say (a detached
    HEAD has no branch)."""
    known = _head_and_branch(want, ref, filters=False)
    if known:
        tip, head, branch = known
        return branch, head, tip

    def ask(*args: str) -> str:
        rc, out, _ = _git(list(args), want, read_only=True, filters=False)
        return out if rc == 0 else ""

    return (
        ask("symbolic-ref", "-q", "HEAD"),
        ask("rev-parse", "--verify", "-q", "HEAD"),
        ask("rev-parse", "--verify", "-q", ref),
    )


def _forget_review(r: dict) -> None:
    """The recorded review tip no longer is what the branch holds: forget it for the rest of this round (a
    later run end never records again), so the Done needs an explicit approval of the tip it brings."""
    r.pop("review_tip", None)
    r.pop("review_at", None)
    r["review_void"] = True


def _record_review_locked(root: Path, ticket: str, new_round: bool = True) -> None:
    """The ticket entered Review (`new_round`), or its run ended while it is in Review: record the tip the
    person is shown now (signed store). Only when no run holds the copy and everything in it is committed;
    otherwise there is no review tip and the Done needs an explicit approval. A run end never MOVES a tip
    recorded in this round (the person may have looked at it already): it only records one when none was
    (the agent's own move to Review while its run was alive), and forgets the recorded one when the branch
    moved on since. The copies lock is held."""
    known = _copy_authority(root, ticket)
    if new_round:
        _copy_authority(root, ticket, lambda r: [r.pop(k, None) for k in REVIEW_KEYS])
    elif known.get("review_void"):
        return
    elif known.get("review_tip"):
        top = _top_of(root)
        if (_branch_tip(top, ticket) if top is not None else None) != known["review_tip"]:
            _copy_authority(root, ticket, _forget_review)
        return
    if tickets.load(root, ticket).get("status") != "review" or _alive_here(root, ticket):
        return
    top = _top_of(root)
    tip = _branch_tip(top, ticket) if top is not None else None
    if tip is None or not _copy_holds_tip(root, top, ticket, tip):
        return

    def record(r):  # decided inside the store update: a void set meanwhile (a Done that saw no tip) wins
        if not r.get("review_void") and not r.get("review_tip"):
            r.update(review_tip=tip, review_at=tickets.now())

    _copy_authority(root, ticket, record)


_DONE_LINE = re.compile(r"Status \w+ -> done|Patched .*\(status \w+ -> done\)")


def _person_done(root: Path, t: dict, since: str) -> bool:
    """THIS Done was made by a person, at or after the review began: the latest history line that moved the
    ticket to Done is a person's (`human:`), not an agent's own Done (agents_may_finish) and not older than
    the review."""
    start = _parse_at(since)
    for h in reversed(history.lines(root, t)):
        if isinstance(h, dict) and _DONE_LINE.fullmatch(str(h.get("text", ""))):
            at = _parse_at(h.get("at"))
            return history.is_person_line(h) and start is not None and at is not None and at >= start
    return False


def _judge_done_locked(root: Path, ticket: str) -> None:
    """The first look at a Done ticket (the Done click, or the sweep when the click found the lock busy):
    the person's Done approves the tip they reviewed only when it IS that tip and nothing had to be saved
    since. Never saves, never merges. The copies lock is held."""
    known = _copy_authority(root, ticket)
    if known.get("done_seen"):
        return
    top = _top_of(root)
    if top is None or safegit.hostile_history(top):
        return  # git cannot be read now: nothing was judged, it is judged again once it can be
    _copy_authority(root, ticket, lambda r: r.update(done_seen=True))  # a retry is never a fresh review
    review_tip, review_at = known.get("review_tip"), known.get("review_at")
    if known.get("review_void") or not review_tip or not isinstance(review_at, str):
        return
    # What the person's page showed at the Done (set by bind_shown, kept across a status bounce): only that
    # very tip can be approved, never "none", never one an agent recorded after it.
    if known.get("done_shown") is not None and known["done_shown"] != review_tip:
        return
    t = tickets.load(root, ticket)
    if t.get("status") != "done" or _alive_here(root, ticket) or not _person_done(root, t, review_at):
        return
    tip = _branch_tip(top, ticket)
    if tip is None or tip != review_tip or not _copy_holds_tip(root, top, ticket, tip):
        return
    _copy_authority(root, ticket, lambda r: r.update(reviewed_tip=tip, reviewed_at=tickets.now()))


def work_branches(root: Path) -> set[str]:
    """The tickets that have a work branch (refs/heads/orch/<ticket>): ONE git call for all of them (the
    dashboard asks for every ticket in Review on each state load). Empty on any problem."""
    try:
        with _scoped(root):
            rc, out, _ = _git(
                ["for-each-ref", "--format=%(refname)", "refs/heads/orch/"],
                root,
                read_only=True,
                filters=False,
            )
    except Exception:  # noqa: BLE001
        return set()
    if rc != 0:
        return set()
    names = (ln.strip().removeprefix("refs/heads/orch/") for ln in out.splitlines())
    return {n for n in names if _TID.fullmatch(n)}


def review_tip(root: Path, ticket: str, branches: set[str] | None = None) -> str | None:
    """The tip recorded for the review shown now (the person's page shows it and sends it back with the
    Done), or None. Read only; never raises. `branches`: work_branches(root) read once by a caller that asks
    for many tickets (no git call per ticket); copies off and no copy registered: nothing to look up."""
    try:
        if ticket in registry(root):
            pass
        elif config.copies_mode(root) == "off":
            return None
        elif branches is not None:
            if ticket not in branches:
                return None
        elif not _has_work(root, ticket):
            return None
        tip = _copy_authority(root, ticket).get("review_tip")
    except Exception:  # noqa: BLE001 - nothing to show: the Done is judged as without a shown tip
        return None
    return tip if isinstance(tip, str) and _SHA.fullmatch(tip) else None


def bind_shown(root: Path, ticket: str, shown) -> bool:
    """A person's Done names the review tip their page showed (`shown`, 40-64 lowercase hex; anything else
    is ignored and the Done is judged as before). Called BEFORE the Done is written: when the branch or the
    recorded review tip is no longer that tip, new changes arrived after they looked, so the recorded tip is
    forgotten (the Done still happens; bringing the work back then waits for their approval of the new tip)
    and False is returned. True otherwise."""
    unbound = shown is None  # a Done without a shown tip (terminal, older clients): as before
    if shown == NO_TIP:
        # The page showed no tip: any tip recorded since (a run ended later) was never seen.
        shown = None
    elif not unbound and (not isinstance(shown, str) or not _SHA.fullmatch(shown)):
        return True

    def stale(r):
        _forget_review(r)
        r["shown_stale"] = True

    def judge(r):  # one store update: what is recorded and what is voided cannot interleave with a run end
        if unbound:
            r.pop("done_shown", None)
            return
        r["done_shown"] = (
            shown or "none"
        )  # kept until the ticket leaves Done: a status bounce cannot clear it
        if shown is None:
            if r.get("review_tip"):
                stale(r)
                result.append(False)
            else:
                r["review_void"] = True
        elif r.get("review_tip") == shown and not r.get("review_void"):
            result.append(None)  # the branch tip is compared below
        else:
            stale(r)
            result.append(False)

    result: list = []
    try:
        if not _has_work(root, ticket):
            return True
        with _scoped(root):
            _copy_authority(root, ticket, judge)
            if result == [None]:
                top = _top_of(root)
                tip = _branch_tip(top, ticket) if top is not None else None
                if tip == shown:
                    return True
                _copy_authority(root, ticket, stale)
                return False
            return not result
    except Exception:  # noqa: BLE001 - never blocks a person's Done: nothing recorded can approve it then
        return True  # no readable store (or anything else odd)


def _record_done_tip(root: Path, ticket: str) -> None:
    """The Done click: cheap and never long blocked (a busy lock leaves the judgement to the sweep)."""
    with _scoped(root), runs.locked(root, LOCK_ID, wait=SWEEP_WAIT):
        _judge_done_locked(root, ticket)


def _bb_state(root: Path, ticket: str, state: str, reason: str = "", commit: str | None = None) -> dict:
    code = _reason_code(reason)
    value = {"state": state, "reason": reason, "reason_code": code, "at": tickets.now()}
    if commit:
        value["commit"] = commit

    def fn(t):
        old = (t.get("work") or {}).get("bring_back") or {}
        if all(old.get(k) == value.get(k) for k in ("state", "reason", "reason_code", "commit")):
            value["at"] = old.get("at", value["at"])
            return tickets.NO_WRITE  # the same answer again: no new revision, "since" stays
        t.setdefault("work", {}).update(bring_back=value)

    tickets.apply_op(root, ticket, fn, by=tickets.SYSTEM)
    # Local retention survives deletion of the ticket itself.
    _mark(root, "kept", ticket, reason=reason, reason_code=code, bring_back=state == "waiting")
    return value


def _finished(root: Path, ticket: str, state: str, commit: str) -> dict:
    """This round is brought back (or had nothing): a branch that shows up again later is not this work."""
    if tickets.load(root, ticket).get("status") == "done":  # reopened meanwhile: the next round starts clean
        _copy_authority(root, ticket, lambda r: r.update(finished=True))
    return _bb_state(root, ticket, state, commit=commit)


def _unmerged_done_work(root: Path, ticket: str) -> bool:
    """Deletion gate: stored flags never authorize deletion; unreadable git means keep."""
    try:
        # The signed store counts too: the pending file is unsigned and agent-writable.
        try:
            authority = _copy_authority(root, ticket)
        except (OSError, ValueError, Refused):
            authority = {"done_seen": True}  # unreadable store: only git (merged or not) decides
        retained = bool(authority.get("done_seen") or authority.get("reviewed_tip")) or any(
            i.get("bring_back") for i in _pending(root)["kept"] if i["ticket"] == ticket
        )
        t = tickets.load(root, ticket) if tickets.ticket_path(root, ticket).exists() else {}
        if (
            t.get("status") != "done"
            and not retained
            and t.get("work", {}).get("bring_back", {}).get("state") != "waiting"
        ):
            return False
        top = _top_of(root)
        if top is None:
            return True
        ref = f"refs/heads/orch/{ticket}"
        known = _head_and_branch(top, ref)
        if known:
            tip, head, current = known
        else:
            if _git(["show-ref", "--verify", "--quiet", ref], top, read_only=True)[0] == 1:
                return False  # no branch: nothing on it can be lost
            return True  # a branch git cannot read (or a project without a commit): kept
        # Merged means: in the project's own branch, with the project ON that branch (a person looking at
        # the work on a detached HEAD or a branch of their own has not brought it back). Without a recorded
        # branch (unreadable store, a copy from before it was recorded) the project must at least be on a
        # branch: a detached HEAD never counts.
        origin = authority.get("origin_branch")
        if not current or (origin and current != origin):
            return True
        # A signed tip (approved, or of a merge attempt) that is not in the project keeps the branch, even
        # when the ref itself was moved back onto something already merged.
        journal = authority.get("journal") if isinstance(authority.get("journal"), dict) else {}
        signed = {c for c in (authority.get("reviewed_tip"), journal.get("tip")) if isinstance(c, str) and c}
        return any(
            _git(["merge-base", "--is-ancestor", commit, "HEAD"], top, read_only=True)[0] != 0
            for commit in sorted(signed | {tip})
            if commit != head
        )
    except Exception:  # noqa: BLE001 - destruction must fail closed
        return True


def _bb_read(top: Path, args: list[str], **kw) -> str:
    rc, out, err = _git(args, top, read_only=True, **kw)
    if rc and err == safegit.HISTORY_REFUSAL:
        raise Refused(HISTORY_NOTE)
    if rc:
        raise Refused("git could not read your folder" + (": " + err if err else ""))
    return out


def _bb_paths(status: str) -> list[str]:
    fields = iter(status.split("\0"))
    paths = []
    for field in fields:
        if not field:
            continue
        if "\ufffd" in field or len(field) < 4:
            raise Refused("git could not read a changed filename")
        paths.append(field[3:])
        if "R" in field[:2] or "C" in field[:2]:
            origin = next(fields, "")
            if not origin:
                raise Refused("git could not read a changed filename")
            paths.append(origin)
    return paths


def _rel_posix(top: Path, p: Path) -> str:
    """`p` below git's top folder, whatever spelling (link, `..`) the workspace root was given in."""
    try:
        return Path(os.path.realpath(p)).relative_to(os.path.realpath(top)).as_posix()
    except ValueError:
        raise Refused(UNREADABLE) from None


def _bb_status(top: Path) -> str:
    """`git status` of the project, without orch's own run state (the lock token changes when recovery
    runs in a new process; neither it nor anything below .orch/run is a person's file)."""
    # --ignored=matching: an ignored folder is ONE entry (node_modules is not listed file by file); the
    # overlap test matches folders as prefixes, so a merge into it still waits.
    status = _bb_read(
        top, ["status", "--porcelain=v1", "-z", "--ignored=matching", "-uall"], strip=False, timeout=60
    )
    local_root = getattr(_ctx, "root", None) or top
    run_dir = _rel_posix(top, local_root / ".orch/run") + "/"
    own_lock = _rel_posix(top, local_root / ".orch/run/tickets/_copies.lock")
    fields = iter(status.split("\0"))
    keep: list[str] = []
    for f in fields:
        if not f:
            continue
        entry = [f]
        if "R" in f[:2] or "C" in f[:2]:  # a rename's origin is the next field, without a status prefix
            entry.append(next(fields, ""))
        if f[3:] == run_dir.rstrip("/") or f[3:].startswith(run_dir) or f[3:] == own_lock:
            continue
        keep.extend(entry)
    return "\0".join(keep)


def _outside(status: str, prep) -> str:
    """A hash of every status entry the merge does not touch (what a recovery must find unchanged)."""
    fields = iter(status.split("\0"))
    entries = []
    for f in fields:
        if not f:
            continue
        entries.append([f[:2], f[3:]])
        if "R" in f[:2] or "C" in f[:2]:
            entries.append(["<-", next(fields, "")])
    keep = sorted(e for e in entries if not _hits(prep, e[1]))
    return hashlib.sha256(json.dumps(keep).encode("utf-8", "surrogateescape")).hexdigest()


def _bb_here(top: Path) -> tuple[str, str]:
    """(the project's commit, its branch); refused on a detached HEAD."""
    known = _head_and_branch(top)
    if known and known[1]:
        return known[0], known[1]
    return _bb_read(top, ["rev-parse", "HEAD"]), _bb_read(top, ["symbolic-ref", "-q", "HEAD"])


def _bb_snapshot(top: Path) -> dict:
    status = _bb_status(top)
    hashes = {}
    kinds = {f[3:]: f[:2] for f in status.split("\0") if len(f) >= 4}
    prep = getattr(_ctx, "snapshot_touched", None) or (set(), set())
    links: dict[Path, bool] = {}

    def linked(parent: Path) -> bool:
        if parent not in links:
            links[parent] = _is_link(parent)
        return links[parent]

    for name in _bb_paths(status):
        p = top / name
        # Never read through a symlink, including a parent directory.
        if any(linked(parent) for parent in p.parents if parent != top and top in parent.parents):
            raise Refused("your folder has a linked path")
        overlap = _hits(prep, name)
        if p.is_symlink():
            raw = os.readlink(p).encode()
        elif p.is_file():
            stat = p.stat()
            untracked = kinds.get(name) in ("!!", "??")
            if overlap and stat.st_size > 8 * 1024 * 1024:
                raise Refused("a changed file is too large to check safely")
            if (untracked and not overlap) or stat.st_size > 8 * 1024 * 1024:
                raw = f"{stat.st_size}:{stat.st_mtime_ns}".encode()
            else:
                raw = p.read_bytes()
        else:
            try:
                st = os.lstat(p)
            except FileNotFoundError:
                raw = b"<deleted>"
            else:
                # A nested repository, a socket, a FIFO: never read, only an overlap with the merge counts.
                if overlap:
                    raise Refused(OVERLAP)
                raw = f"other:{st.st_mode}:{st.st_mtime_ns}".encode()
        hashes[name] = hashlib.sha256(raw).hexdigest()
    head, branch = _bb_here(top)
    data = {
        "head": head,
        "branch": branch,
        "status": status,
        "files": hashes,
    }
    data["hash"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return data


def _bb_merge(top: Path, args: list[str]):
    before = getattr(_ctx, "deadline", None)
    _ctx.deadline = None
    try:
        return _git(args, top, BRING_BACK_TIMEOUT, identity=True)
    finally:
        _ctx.deadline = before


def _fsck(top: Path, *ids: str) -> int:
    """rc of orch's object check over the history of `ids` (see safegit.FSCK_FORMAT_OK); 124: it ran out of
    time. The sweep is detached, so the check gets its full time, like the merge."""
    before = getattr(_ctx, "deadline", None)
    _ctx.deadline = None
    try:
        return _git(
            ["fsck", "--no-dangling", "--no-reflogs", "--no-progress", *ids],
            top,
            FSCK_TIMEOUT,
            read_only=True,
        )[0]
    finally:
        _ctx.deadline = before


def _blob_ids(top: Path, commit: str, names: list[str]) -> dict[str, str]:
    """{name: blob id in `commit`}, many names per git call. A name git does not answer plainly (not in that
    commit, or read as something else) is left out: the caller asks for it alone."""
    ids: dict[str, str] = {}
    for chunk in _chunks([f"{commit}:{name}" for name in names]):
        rc, out, _ = _git(["rev-parse", *chunk], top, read_only=True)
        got = out.splitlines()
        if rc == 0 and len(got) == len(chunk) and all(_SHA.fullmatch(g) for g in got):
            ids.update(zip((spec[len(commit) + 1 :] for spec in chunk), got, strict=True))
    return ids


def _files_match(top: Path, touched, commit: str, also: tuple = ()) -> bool:
    """Every touched file in the folder hashes (in Python: git's stat shortcut is not trusted) to the blob id
    of `commit` (mode 100644/100755 only; a missing file, link or gitlink is skipped: refused before the
    merge already). A file that changed since `commit` (its blob differs from the index) cannot be checked
    against it: the check does not pass, so a swapped file cannot hide behind a later `git add`. `also`: a
    file may instead hold the content of one of those other commits, or be absent when that commit has none
    (a project moved back to the commit before the merge keeps the merged files as its own modifications)."""
    listing = _bb_read(top, ["ls-files", "-s", "-z"], strip=False)
    index = {}
    for entry in listing.split("\0"):
        meta, _, name = entry.partition("\t")
        parts = meta.split()
        if name and len(parts) == 3 and parts[2] == "0":
            index[name] = (parts[0], parts[1])
    crlf = _crlf_checkout(top)
    plain = [n for n in touched if index.get(n, ("",))[0] in ("100644", "100755")]
    known = _blob_ids(top, commit, plain) if commit != "HEAD" and len(plain) > 1 else {}
    for name in plain:
        blob = index[name][1]
        if commit != "HEAD":
            rc, there = 0, known.get(name)
            if there is None:
                rc, there, _ = _git(["rev-parse", "--verify", "-q", f"{commit}:{name}"], top, read_only=True)
            if rc or there != blob:
                return False  # changed since (or unreadable): never passed unchecked, a person looks
        path = top / name
        if also and not os.path.lexists(path):
            if any(
                _git(["rev-parse", "--verify", "-q", f"{c}:{name}"], top, read_only=True)[0] != 0
                for c in also
            ):
                continue  # deleted by the merge, left deleted
        try:
            if path.is_symlink() or not path.is_file():
                return False
            if path.stat().st_size > 8 * 1024 * 1024:  # too big to read at once: raw bytes only, streamed
                h = hashlib.sha256() if len(blob) == 64 else hashlib.sha1()
                h.update(b"blob %d\0" % path.stat().st_size)
                with path.open("rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                ok = h.hexdigest() == blob
            else:
                data = path.read_bytes()
                ok = _bytes_match_blob(data, blob, crlf)
                for c in also if not ok else ():
                    rc, other, _ = _git(["rev-parse", "--verify", "-q", f"{c}:{name}"], top, read_only=True)
                    ok = rc == 0 and _bytes_match_blob(data, other, crlf)
                    if ok:
                        break
        except OSError:
            return False
        if not ok:
            return False
    return True


_FSCK_OBJECT_LINE = re.compile(
    r"^(?:error: )?(?:"
    r"(?P<a>[0-9a-f]{40,64}): (?:object corrupt or missing|hash-path mismatch)|"
    r"hash mismatch (?P<b>[0-9a-f]{40,64})|"
    r"missing (?:blob|tree|commit|tag) (?P<c>[0-9a-f]{40,64})|"
    r"broken link from\s+\S+ (?P<d>[0-9a-f]{40,64})|"
    r"unable to unpack header of \.?\S*objects/(?P<e>[0-9a-f]{2})/(?P<f>[0-9a-f]{38,62})|"
    r"inflate: .*|unable to unpack .*|(?:\./|\.git/|/)\S*objects/(?P<g>[0-9a-f]{2})/(?P<h>[0-9a-f]{38,62}).*"
    r")"
)


def _history_ok_below(top: Path, commit: str) -> bool:
    """The objects reachable from `commit` check out. Plain fsck reports a bad object ANYWHERE in the shared
    store (a swapped blob the rolled-back merge read stays in it, unreachable from `commit`): so its report
    is read, line by line, in the per-object forms only: every bad object it names must be unreachable
    from `commit`; any other line (a damaged pack, an index, a checksum, anything new) is a failure."""
    try:
        with _no_deadline():
            rc, out, err = _git(
                ["fsck", "--no-dangling", "--no-reflogs", "--no-progress", commit],
                top,
                FSCK_TIMEOUT,
                read_only=True,
            )
        if rc == 0:
            return True
        if rc == 124:
            return False
        bad: set[str] = set()
        for ln in f"{out}\n{err}".splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("hint:"):
                continue
            m = _FSCK_OBJECT_LINE.match(ln)
            if not m or "pack" in ln or "checksum" in ln or ".idx" in ln:
                return False
            g = m.groupdict()
            ids = [g[k] for k in "abcd" if g[k]]
            for pm in re.finditer(r"objects/([0-9a-f]{2})/([0-9a-f]{38,62})", ln):  # the stored-at id too
                ids.append(pm.group(1) + pm.group(2))
            if g["e"] and g["f"]:
                ids.append(g["e"] + g["f"])
            if g["g"] and g["h"]:
                ids.append(g["g"] + g["h"])
            if not ids:
                return False  # a line that names no object proves nothing about the commit's own objects
            bad.update(ids)
        if not bad:
            return False  # nothing named: not proven fine
        listing = _bb_read(top, ["rev-list", "--objects", commit], strip=False)
        reachable = {ln.split(" ", 1)[0] for ln in listing.splitlines() if ln}
        return not (bad & reachable)
    except (OSError, ValueError, Refused):
        return False


def _index_flagged(top: Path) -> bool:
    """Any tracked file marked assume-unchanged / skip-worktree / otherwise not a plain entry in the shared
    index: git would then not see (and a --hard could overwrite) a person's edit there."""
    listing = _bb_read(top, ["ls-files", "-v", "-z"], strip=False)
    return any(f and not f.startswith("H ") for f in listing.split("\0"))


def _done_round(root: Path, ticket: str) -> int:
    """Which Done this is: a counter in the signed record that leaving Done (a reopen) raises, in the same
    step that clears the approval. A Done -> reopen -> Done bounce is a different Done."""
    try:
        return int(_copy_authority(root, ticket).get("done_round") or 0)
    except (OSError, ValueError, TypeError, Refused):
        return -1


def _still_approved(root: Path, ticket: str, tip: str, round_: int, control: bool = False) -> bool:
    """The ticket is Done, in the SAME Done as when the merge started (no reopen in between, also when it is
    Done again by now), and the person's approval of `tip` is still the current signed one."""
    try:
        return (
            round_ >= 0
            and _done_round(root, ticket) == round_
            and tickets.load(root, ticket).get("status") == "done"
            and _copy_authority(root, ticket).get("reviewed_tip") == tip
            and (not control or _copy_authority(root, ticket).get("controls_tip") == tip)
        )
    except (OSError, ValueError, KeyError, Refused):
        return False


def _roll_back(top: Path, prep, touched, pre: dict, merge_commit: str, written: dict) -> str:
    """Put the project back to `pre` after orch's own merge commit. "verified": back, and the restored files
    and the pre-merge history check out; "unverified": back, but that check failed; "kept": not rolled back.
    `reset --keep` first (it refuses over any file whose bytes differ from the index). When the folder holds
    exactly what the merge wrote (bad bytes included: a swapped blob; compared with the hashes `written` taken
    in memory right after the merge, never with object-store content the agent can rewrite), that is no
    edit of the person's and `reset --hard` puts it back; a person's edit after the merge is never thrown
    away. Only when HEAD and the branch are still the merge's and the folder NOW (re-read: the check can
    take minutes) holds no change outside the merged files."""
    now = _bb_status(top)
    clean = not any(
        f[:2] != "!!" and ("R" in f[:2] or "C" in f[:2] or not _hits(prep, f[3:]))
        for f in now.split("\0")
        if f
    )
    if not (clean and _bb_here(top) == (merge_commit, pre["branch"])):
        return "kept"
    if _git(["reset", "--keep", pre["head"]], top)[0] != 0:
        if (
            _written_hashes(top, touched) != written
            or any(v in ("other", "unreadable", "link") for v in written.values())
            or _git(["diff", "--cached", "--quiet", "--no-renames", merge_commit], top, read_only=True)[0]
            != 0
            or any(f[:2] in ("??", "!!") and _hits(prep, f[3:]) for f in _bb_status(top).split("\0") if f)
            or _index_flagged(top)
        ):
            return "kept"  # untracked or ignored files, folders, links: a --hard could delete a person's
        if _git(["reset", "--hard", pre["head"]], top)[0] != 0:
            return "kept"
    if _files_match(top, touched, pre["head"]) and _history_ok_below(top, pre["head"]):
        return "verified"
    return "unverified"


def _written_hashes(
    top: Path, touched, merge_end_ns: int | None = None, merge_start_ns: int | None = None
) -> dict:
    """What the merged files hold on disk right after the merge, as Python hashes taken HERE (in memory, out
    of the agent's reach): the folder is untouched since the merge exactly while it still hashes to this.
    A person's edit differs from it; so does anything written to the folder later."""
    out: dict = {}
    for name in touched:
        path = top / name
        try:
            if path.is_symlink():
                out[name] = "link"
            elif not os.path.lexists(path):
                out[name] = "absent"
            elif path.is_file():
                out[name] = "file:" + hashlib.sha256(path.read_bytes()).hexdigest()
                mt = path.stat().st_mtime_ns
                if (merge_end_ns is not None and mt > merge_end_ns) or (
                    merge_start_ns is not None and mt < merge_start_ns - 2_000_000_000
                ):
                    out[name] = "other"  # not written while the merge ran: not the merge's output
            else:
                out[name] = "other"  # a folder or anything else: never part of what the merge wrote
        except OSError:
            out[name] = "unreadable"
    return out


def _after_merge(top: Path, touched, merge_commit: str) -> str | None:
    """Checked after the merge, in the same locked section: what the merge WROTE is what its commit says.
    The copy shares the project's object folder, so a blob swapped between the check before the merge and
    the merge itself would land on disk (and may be swapped back afterwards). None: fine; "later": the
    object check ran out of time; "bad": a file or object differs from its id."""
    rc = _fsck(top, merge_commit)
    if rc == 124:
        return "later"
    if rc != 0 or not _files_match(top, touched, merge_commit):
        return "bad"
    return None


def _set_journal(root: Path, ticket: str, value: dict | None) -> None:
    """The record of one merge attempt lives in the signed copies store (never in the project's agent-
    writable files): only orch can write one that a recovery trusts."""

    def update(r):
        if value is None:
            r.pop("journal", None)
        else:
            r["journal"] = value

    _copy_authority(root, ticket, update)


def _file_text(top: Path, name: str) -> str | None:
    path = top / _bb_read(top, ["rev-parse", "--git-path", name])
    try:
        return path.read_text(encoding="utf-8", errors="replace") if not path.is_symlink() else None
    except OSError:
        return None


def _recover(root: Path, top: Path, ticket: str, journal) -> str | None:
    """What is left of an earlier attempt. None: nothing (go on). Else the reason to wait. The journal is
    only cleared when the folder shows the attempt is over; it is never cleared while it still matches.

    A merge in progress is aborted ONLY when it is provably orch's own: the signed journal names its tip
    and the commit it started from, HEAD, its branch, ORIG_HEAD and MERGE_MSG agree, the paths the merge
    touches are the recorded ones, and every status entry outside them is exactly as before the merge (the
    merge only ever started with a clean index, so the abort cannot drop a person's staged change)."""
    journal = journal if isinstance(journal, dict) else None
    rc, merge_head, _ = _git(["rev-parse", "--verify", "-q", "MERGE_HEAD"], top, read_only=True)
    if rc != 0 and journal is None:
        return None
    head = _bb_read(top, ["rev-parse", "HEAD"])
    if rc == 0:
        if journal is None or merge_head != journal.get("tip") or head != journal.get("pre_head"):
            return MERGING
        # Only a fresh attempt is undone: later, the person may have resolved and staged by hand.
        started = _parse_at(journal.get("started_at"))
        if started is None or not 0 <= time.time() - started <= RECOVER_SECONDS:
            return MERGING
        orc, orig, _ = _git(["rev-parse", "--verify", "-q", "ORIG_HEAD"], top, read_only=True)
        brc, branch, _ = _git(["symbolic-ref", "-q", "HEAD"], top, read_only=True)
        message = _file_text(top, "MERGE_MSG") or ""
        wrote = journal.get("message")
        if (
            orc
            or orig != journal.get("pre_head")
            or brc
            or branch != journal.get("pre_branch")
            or not isinstance(wrote, str)
            or message.splitlines()[:1] != [wrote]
        ):
            return MERGING
        touched = _touched(top, journal["tip"])
        if _digest(touched) != journal.get("touched"):
            return MERGING
        # The index is still what the merge wrote: unmerged entries of a conflict, or (a merge stopped
        # without one) exactly the checked tree. A path resolved and staged by hand is never thrown away.
        unmerged = _bb_read(top, ["ls-files", "--unmerged", "-z"], strip=False)
        tree = journal.get("tree")
        if not unmerged and (
            not isinstance(tree, str)
            or _git(["diff", "--cached", "--quiet", "--no-renames", tree], top, read_only=True)[0] != 0
        ):
            return MERGING
        prep = _prep(touched)
        if _outside(_bb_status(top), prep) != journal.get("outside"):
            return MERGING
        if _bb_merge(top, ["merge", "--abort"])[0]:
            return MERGING
        _ctx.snapshot_touched = prep
        if _bb_snapshot(top)["hash"] != journal.get("pre_hash"):
            return CHANGED
        _set_journal(root, ticket, None)
        return None
    if head != journal.get("pre_head"):
        # Is orch's own merge commit M (parents [pre_head, tip]) in the history since? Then it never counts as
        # merged before its post-merge check has passed, whatever was committed on top meanwhile, and whatever
        # the journal says (a stop between the merge and the journal write leaves no verdict at all).
        listing = _bb_read(
            top, ["rev-list", "--parents", "--merges", f"{journal.get('pre_head')}..HEAD"], strip=False
        )
        mine = next(
            (
                f[0]
                for f in (line.split() for line in listing.splitlines())
                if len(f) == 3 and f[1:] == [journal.get("pre_head"), journal.get("tip")]
            ),
            None,
        )
        if mine is not None:
            if _bb_read(top, ["rev-parse", f"{mine}^{{tree}}"]) != journal.get("tree"):
                return UNVERIFIED  # orch's merge commit holds something else than was checked: a person looks
            if journal.get("post_check") == "bad":
                return UNVERIFIED  # a failed check stays until a person has looked
            _set_journal(root, ticket, {**journal, "post_check": "pending", "merge_commit": mine})
            names = _bb_read(
                top, ["diff", "--name-only", "--no-renames", "-z", journal["pre_head"], mine], strip=False
            )
            problem = _after_merge(top, [n for n in names.split("\0") if n], mine)
            if problem == "bad":
                _set_journal(root, ticket, {**journal, "post_check": "bad", "merge_commit": mine})
            if problem:
                return VERIFY_TIME if problem == "later" else UNVERIFIED
            # passed on this very commit: it is orch's merge, recorded as such (the normal checks follow)
            if tickets.load(root, ticket).get("status") != "done" or (
                _copy_authority(root, ticket).get("reviewed_tip") != journal.get("tip")
            ):
                return UNVERIFIED  # reopened meanwhile (or not approved again): the Done is withdrawn
            _copy_authority(root, ticket, lambda r: r.update(merged=mine))
        _set_journal(root, ticket, None)  # orch's merge finished, or the person moved on: checks run again
        return None
    if journal.get("post_check"):
        # orch's merge was committed and its check did not pass, and the project is back at the commit before
        # it (the person moved it back): nothing is left to undo. The ordinary checks (overlap, index) judge
        # the files that may still be modified in the folder.
        # (orch's own rollback leaves the same state when its verification failed: that stays for a person)
        if (
            _files_match(
                top,
                _touched(top, journal["tip"]),
                head,
                also=tuple(
                    c for c in (journal.get("tip"), journal.get("merge_commit")) if isinstance(c, str)
                ),
            )
            and _fsck(top, head) == 0
        ):
            _set_journal(root, ticket, None)
            return None
        return OBJECTS_BAD
    if journal.get("touched"):
        _ctx.snapshot_touched = _prep(_touched(top, journal["tip"]))
    if _bb_snapshot(top)["hash"] == journal.get("pre_hash"):
        _set_journal(root, ticket, None)  # the merge never started: nothing to undo
        return None
    # A clean merge killed after it wrote the index and files but before its commit (git writes no
    # MERGE_HEAD then): when the index is EXACTLY the checked result, a two-way read-tree from it back to
    # HEAD is its inverse; git refuses it for any file that differs from the index (a later edit stays).
    tree = journal.get("tree")
    if (
        isinstance(tree, str)
        and re.fullmatch(r"[0-9a-f]{40,64}", tree)
        and _git(["diff", "--cached", "--quiet", "--no-renames", tree], top, read_only=True)[0] == 0
        and _bb_merge(top, ["read-tree", "-m", "-u", tree, "HEAD"])[0] == 0
        and _bb_snapshot(top)["hash"] == journal.get("pre_hash")
    ):
        _set_journal(root, ticket, None)
        return None
    return INTERRUPTED_BB


def _digest(paths: list[str]) -> str:
    return hashlib.sha256(json.dumps(sorted(paths)).encode("utf-8", "surrogateescape")).hexdigest()


def _bring_back_locked(root: Path, ticket: str) -> dict | None:
    """Bring the work of a Done ticket back, with the copies lock held. One unit: once it has started, every
    git call in it runs with its own limit, never with what is left of a sweep's time box (ORCH-3072: after a
    long object check or merge the roll-back's `git reset` got 1 s and was killed in the person's project)."""
    with _no_deadline(), _one_look():
        return _bring_back_whole(root, ticket)


def _bring_back_whole(root: Path, ticket: str) -> dict | None:
    t = tickets.load(root, ticket)
    if t.get("status") != "done" or _multi_ticket(root, ticket):  # several projects: by pull request
        return None

    def wait(reason):
        return _bb_state(root, ticket, "waiting", reason)

    journal_written = False
    merge_started = False
    _ctx.preview = {}
    try:
        top = _top_of(root)
        if top is None:
            return wait(UNREADABLE)
        want = _want(root, ticket)
        if _alive_here(root, ticket):
            return wait("a helper is still working in the copy")
        # The Done click found the lock busy: judge it now, BEFORE anything is saved.
        with contextlib.suppress(OSError, ValueError, Refused):
            _judge_done_locked(root, ticket)
        copy_there = want is not None and os.path.lexists(want)
        if copy_there:
            if _is_link(want) or not _owned(root, want) or not _is_our_worktree(top, want):
                return wait("git could not confirm this is your copy")
            ok, why = _save_leftovers(want, ticket, top)
            if not ok:
                return wait(why)
        try:
            authority = _copy_authority(root, ticket)
        except (OSError, ValueError, Refused):
            return wait(APPROVAL_NEEDED)
        ref = f"refs/heads/orch/{ticket}"
        rc, tip, _ = _git(["rev-parse", "--verify", ref], top, read_only=True)
        if rc:
            if not copy_there and _git(["show-ref", "--verify", "--quiet", ref], top, read_only=True)[0] == 1:
                return _bb_state(root, ticket, "none")  # no branch, no copy: nothing is left to bring back
            tip = _bb_read(top, ["rev-parse", "--verify", ref])  # says why it cannot be read
        why = _recover(root, top, ticket, authority.get("journal"))
        if why:
            return wait(why)
        # Merged (or nothing to do) is judged only on the project's own recorded branch, with the
        # project ON it: a person looking at the work (detached, or a branch of their own) is not a merge.
        origin = authority.get("origin_branch")
        if not origin:
            return wait("The original project branch was not recorded. A person needs to check it.")
        # The project's commit, read once: every check below is about THIS commit, and the snapshot right
        # before the merge must still find the project on it.
        head, branch = _bb_here(top)
        if branch != origin:
            return wait("your project is on another branch")
        base = authority.get("base")

        def ancestor(a: str, b: str) -> bool:
            return _git(["merge-base", "--is-ancestor", a, b], top, read_only=True)[0] == 0

        bases = _bases(top, head, tip)
        if tip in bases:
            # Nothing to bring back (the saved tip is already in the project): no merge, no approval needed.
            if bool(base) and _bb_read(top, ["rev-list", "--count", f"{base}..{tip}"]) == "0":
                return _finished(root, ticket, "none", head)
            # "Merged" is certified only for orch's own merge commit, or for the tip a person approved with
            # the project's files matching it (a branch moved by somebody else is not a merge).
            mine = authority.get("merged")
            if isinstance(mine, str) and re.fullmatch(r"[0-9a-f]{40,64}", mine) and ancestor(tip, mine):
                if ancestor(mine, "HEAD"):
                    return _finished(root, ticket, "merged", head)
            if authority.get("reviewed_tip") != tip or _paths_differ(top, base, tip):
                return wait(MERGED_OUTSIDE)
            return _finished(root, ticket, "merged", head)
        if authority.get("finished"):
            return wait(FOREIGN)  # this round was brought back; the branch moved on without orch
        # The project still holds the commit the copy started from, and the branch grew from it: a dropped
        # or rewritten commit (a secret taken out again) would come back with the branch's history.
        # (In a commit both sides have = in both sides.)
        if not base or not bases or (base != bases[0] and not ancestor(base, bases[0])):
            return wait(BASE_CHANGED)
        if _committed_conflict(top, tip, head):
            return wait(CONFLICT_PENDING)
        control = _control_paths(top, tip, head)
        hard = _hard_refusal(root, top, control)
        if hard:
            return wait(hard)
        if authority.get("reviewed_tip") != tip:
            return wait(NEW_CHANGES if authority.get("shown_stale") else APPROVAL_NEEDED)
        if control and authority.get("controls_tip") != tip:
            return wait(
                "Your work touches files that control orch or git ("
                + control[0]
                + "). A person has to review that before it is brought back."
            )
        # The real merge only runs when git already computed it as clean: a conflict never reaches the
        # project folder, so a failure never needs an abort.
        tree, clean = _preview(top, tip, head)
        if tree is None:
            return wait(CRISS_CROSS)
        if not clean:
            return wait(UPDATE)
        if _operation_running(top, OPERATIONS):
            return wait("a merge or another git operation is in progress in your folder")
        # The same folder however it is spelled (a link in the workspace path, case on Windows).
        if helpers_in_folder(root, top):
            return wait("a helper is still working in your folder")
        # A repository setting can change what `git merge` does (branch.<b>.mergeOptions: --squash,
        # --no-commit, -s ours). It is not something orch can switch off here: refuse it.
        own = f"branch.{origin.removeprefix('refs/heads/')}.mergeoptions"
        # Settings that make the real merge (or its checkout) write something else than merge-tree computed:
        # only their defaults are accepted (safegit cannot pin them per call).
        rc, found, _ = _git(
            ["config", "--null", "--get-regexp", MERGE_SETTINGS + r"|^branch\..*\.mergeoptions$"],
            top,
            read_only=True,
        )
        if rc not in (0, 1):
            return wait(UNREADABLE)
        settings = [rec.partition("\n")[::2] for rec in found.split("\0") if rec] if rc == 0 else []
        if any(key == own and value.strip() for key, value in settings):
            return wait(CRISS_CROSS)
        for key, value in settings:
            if key.endswith(".mergeoptions"):
                continue  # another branch's
            if value.strip().lower() not in MERGE_DEFAULTS.get(key.lower(), ()):
                return wait(SETTINGS)
        # git merge refuses with staged changes anyway; checking first means the merge only ever starts
        # from an index equal to HEAD (an abort can then never drop a person's staged change).
        rc, _, _ = _git(["diff", "--cached", "--quiet", "--no-renames"], top, read_only=True)
        if rc == 1:
            return wait(STAGED)
        if rc:
            return wait(UNREADABLE)
        touched = _touched(top, tip, head)
        if any("\ufffd" in p for p in touched):
            return wait("git could not read a changed filename")
        prep = _prep(touched)
        _ctx.snapshot_touched = prep
        pre = _bb_snapshot(top)
        if (pre["head"], pre["branch"]) != (head, origin):
            return wait(CHANGED)  # the project moved on while it was checked
        if any(_hits(prep, b) for b in _bb_paths(pre["status"])):
            return wait(OVERLAP)
        tracked = _bb_read(top, ["ls-files", "-z"], strip=False).split("\0")
        if _name_clash(touched, (p for p in tracked if p)):
            return wait(NAME_CLASH)
        if _index_mismatch(top, touched):
            return wait(OVERLAP)
        if touched and _special_attributes(top, tip, touched):
            return wait("files need special handling: bring them back by hand")
        deadline = getattr(_ctx, "deadline", None)
        if deadline is not None and deadline - time.monotonic() < 60:
            return wait("saving needs more time; the next sweep will try again")
        journal = {
            "pre_head": pre["head"],
            "pre_branch": pre["branch"],
            "tip": tip,
            "tree": tree,
            "touched": _digest(touched),
            "outside": _outside(pre["status"], prep),
            "pre_hash": pre["hash"],
            "started_at": tickets.now(),
            # one line: a title cannot add trailers (Co-authored-by: ...) to a commit on the person's branch
            "message": " ".join(f"orch: {ticket} {t.get('title', '')}".split())[:200],
        }
        # this Done's identity comes from the SAME signed snapshot as the approval (reviewed_tip/controls_tip)
        round_at_start = int(authority.get("done_round") or 0)
        _set_journal(root, ticket, journal)
        journal_written = True
        if _bb_snapshot(top) != pre:
            return wait(CHANGED)
        if tickets.load(root, ticket).get("status") != "done":
            return None  # reopened while this was prepared: the Done that approved it is withdrawn
        if _alive_here(root, ticket):
            return wait("a helper is still working in the copy")
        # Git does not re-hash objects while it merges, and the copy shares the project's object folder: check
        # that what the merge reads is what its ids say, in this same locked section, right before it.
        # (Residual: a process the agent left running after its run ended is not covered by _alive_here.)
        # (No --strict. orch's fsck call ignores only a listed set of format-only messages of old imported
        # history (safegit.FSCK_FORMAT_OK); ANY other non-zero result refuses. The sweep is detached, so the
        # check gets its full time, like the merge.)
        rc = _fsck(top, tip, pre["head"])
        if rc == 124:
            return wait("checking the stored history needs more time; the next sweep will try again")
        if rc:
            return wait(OBJECTS_BAD)
        merge_started = True
        merge_start_ns = time.time_ns()
        rc, _, _ = _bb_merge(
            top,
            [
                "merge",
                "--no-verify-signatures",
                "--no-ff",
                "--commit",
                "--no-squash",
                "-s",
                "ort",
                "--no-edit",
                "--no-autostash",
                "--no-rerere-autoupdate",
                # an ignored file written after the last snapshot: kept where git honours this (merge-ort's
                # checkout does not yet; the window is the moment between the last snapshot and this call)
                "--no-overwrite-ignore",
                "-m",
                journal["message"],
                tip,
            ],
        )
        merge_end_ns = time.time_ns()  # a file stamped later than this was not written by the merge
        if rc:
            # Never a blind abort: only a merge the signed journal proves is orch's own is undone.
            return wait(_recover(root, top, ticket, journal) or UPDATE)
        made, *rest = _bb_read(top, ["rev-parse", "HEAD", "HEAD^{tree}", "HEAD^@"]).split()
        if rest != [tree, pre["head"], tip]:  # its files, its two parents
            return wait(CHANGED)  # the journal stays: this merge commit is not what was checked
        done_round = round_at_start
        written = _written_hashes(
            top, touched, merge_end_ns, merge_start_ns
        )  # in memory, right after the merge
        # Recorded in the signed journal BEFORE the check (it can take minutes and orch may be stopped in it):
        # ancestry alone never certifies this merge; _recover re-runs the check for "pending" and keeps "bad".
        _set_journal(root, ticket, {**journal, "post_check": "pending", "merge_commit": made})
        if not _still_approved(root, ticket, tip, done_round, bool(control)):
            # reopened while the merge ran (the reopen waits for this lock only briefly): the Done that
            # approved it is withdrawn, orch's own fresh merge goes back
            if _roll_back(top, prep, touched, pre, made, written) == "verified":
                _set_journal(root, ticket, None)
                return None
            return wait(UNVERIFIED)
        problem = _after_merge(top, touched, made)
        if not problem and not _still_approved(root, ticket, tip, done_round, bool(control)):
            problem = "reopened"  # the check takes minutes: a reopen during it withdraws the Done as well
        if problem == "bad":
            _set_journal(root, ticket, {**journal, "post_check": "bad", "merge_commit": made})
        if problem == "later":
            return wait(VERIFY_TIME)  # the merge is in; the next sweep checks again
        if problem:
            outcome = _roll_back(top, prep, touched, pre, made, written)
            if outcome == "verified" and problem == "reopened":
                _set_journal(root, ticket, None)
                return None
            if outcome == "verified":
                _set_journal(root, ticket, None)  # rolled back and verified: nothing of the merge is left
                return wait(FILES_CHANGED)
            # the journal stays: a person needs to look. Rolled back but not verified: the stored history is
            # in doubt; not rolled back: the unchecked merge is in the branch.
            return wait(OBJECTS_BAD if outcome == "unverified" else UNVERIFIED)
        try:
            after = _bb_snapshot(top)
            compare = ("branch", "status", "files")
        except (MemoryError, OSError):
            after = {"branch": _bb_read(top, ["symbolic-ref", "-q", "HEAD"]), "status": _bb_status(top)}
            if _bb_read(top, ["rev-parse", "HEAD"]) != made:
                return wait(CHANGED)
            compare = ("branch", "status")
        if any(after[k] != pre[k] for k in compare):
            return wait(CHANGED)
        _copy_authority(root, ticket, lambda r: r.update(merged=made))  # orch's own merge commit
        if _unmerged_done_work(root, ticket):
            return wait("the helper added more changes while saving; nothing was removed")
        result = _finished(root, ticket, "merged", made)
        _set_journal(root, ticket, None)
        return result
    except (OSError, MemoryError, ValueError, Refused) as e:
        return wait(str(e) or "git could not inspect your folder")
    finally:
        _ctx.snapshot_touched = None
        _ctx.preview = None
        if journal_written and not merge_started:
            with contextlib.suppress(OSError, ValueError, Refused):
                _set_journal(root, ticket, None)


def bring_back(root: Path, ticket: str) -> dict | None:
    if not _TID.fullmatch(ticket):
        raise Refused("That is not a ticket id.")
    with _scoped(root), runs.locked(root, LOCK_ID, wait=LOCK_WAIT):
        return _bring_back_locked(root, ticket)


def _agent_ticket(root: Path) -> str | None:
    """None for a person. For an agent: the ticket of its LIVE run record. ORCH_RUN and ORCH_TICKET must
    name the claim record of that ticket (same run id, a live process); an agent context that cannot be
    tied to one (raw or forged variables, another ticket's run, a dead run) is refused."""
    run, tid = os.environ.get("ORCH_RUN"), os.environ.get("ORCH_TICKET")
    agent = any(os.environ.get(k) for k in adapters.HELPER_MARKS)
    if not agent and not tickets.agent_tool():
        return None
    refused = Refused("Only a person or this ticket's running helper can do this.")
    if not run or not isinstance(tid, str) or not _TID.fullmatch(tid):
        raise refused
    rec = runs.read(root, tid)
    if (
        not rec
        or rec.get("run") != run
        or rec.get("ticket", tid) != tid
        or not runs.snapshot(root, rec=rec).alive
    ):
        raise refused
    return tid


def update_copy(root: Path, ticket: str) -> str:
    from orch import sandbox_copies, sandbox_door

    own = _agent_ticket(root)
    if own is not None and own != ticket:
        raise Refused("Only a person or this ticket's running helper can do this.")
    inside = sandbox_door.inside()  # then only the lock and the list are outside; git works here (ORCH-4382)
    at = sandbox_door.ask("copy-update") if inside else {}
    held = contextlib.nullcontext() if inside else runs.locked(root, LOCK_ID, wait=LOCK_WAIT)
    with _scoped(root), held:
        want, head = (Path(at["copy"]), at["head"]) if inside else sandbox_copies._update_from(root, ticket)
        if not _same(Path.cwd(), want) and want not in Path.cwd().resolve().parents:
            raise Refused("Run this command inside the ticket's copy.")
        if _bb_read(want, ["symbolic-ref", "-q", "HEAD"]) != f"refs/heads/orch/{ticket}":
            raise Refused("The copy is on another branch.")
        if own is None and _alive_here(root, ticket):
            raise Refused("The helper is working in this copy: ask it to update instead.")
        rc, _, _ = _git(
            [
                "merge",
                "--no-verify-signatures",
                "--no-edit",
                "--no-autostash",
                "--no-rerere-autoupdate",
                head,
            ],
            want,
            30,
            identity=True,
        )
    if rc:
        return (
            "Resolve the conflicts in your copy and commit, then run orch copy update " + ticket + " again."
        )
    if not inside:  # else the wrapper does it when the run ends
        on_run_ended(root, ticket)
    return "Copy updated. Commit any remaining changes; saving will be retried when the run ends."


def ask_update(root: Path, ticket: str) -> str:
    from orch import runs_live

    if not isinstance(ticket, str) or not _TID.fullmatch(ticket):
        raise Refused("That is not a ticket id.")
    tickets.load(root, ticket)
    own = _agent_ticket(root)
    if own is not None and own != ticket:
        raise Refused("Only a person or this ticket's helper can ask it to update.")
    if not runs_live.session_exists(root, ticket):
        raise Refused("There is no session for this ticket; start the helper again.")
    text = f"Your project changed in the same places. Run `orch copy update {ticket}`, resolve and commit."
    result = runs_live.send(root, ticket, "system:copies", text)
    return runs_live.send_text(result, ticket)


# ---------------------------------------------------------------- routing


def _alive_here(root: Path, ticket: str) -> dict | None:
    rec = runs.read(root, ticket)
    return rec if runs.snapshot(root, rec=rec).held else None


@contextlib.contextmanager
def _scoped(root: Path):
    """The workspace root for every safegit call of this thread, set and always reset (no stale value)."""
    before = getattr(_ctx, "root", None)
    _ctx.root = root
    try:
        yield
    finally:
        _ctx.root = before


def route(root: Path, ticket: str) -> tuple[Path, list[str], list]:
    """See _route."""
    with _scoped(root):
        return _route(root, ticket)


def _route(root: Path, ticket: str) -> tuple[Path, list[str], list]:
    """Where does this ticket's agent work: (folder, notes, after). Call it inside start_lock, with the claim
    in the same lock. The ticket keeps its copy for life; a new copy is made only when the setting asks for
    one (together: another alive run is in the project folder; always), git can make it, and fewer than
    `workflow.copies_max` copies exist. Anything else: the project folder.
    Under the lock only the quick part happens (decide, git worktree, register). `after` are the slow steps
    (harness files, the setup command, the ticket's record): call them once the lock is released."""
    rec = _alive_here(root, ticket)
    if rec:  # a run is on (or about to take over) this ticket: it stays where it is
        return workdir_for(root, rec), [], []
    reg = registry(root).get(ticket)
    if reg and _is_multi(reg.get("paths")):  # ORCH-3008: several projects: the run works in the workspace
        _group(root, ticket)
        return root, [], []
    if reg:
        why = _move_legacy(root, ticket)
        if why:
            _note(root, ticket, LEGACY_MOVE_NOTE.format(why=why), "")
            return root, [LEGACY_MOVE_NOTE.format(why=why)], []
        reg = registry(root).get(ticket) or reg
        for e in reg["paths"]:
            if _mine(root, ticket, e):

                def refresh(e=e) -> list[str]:  # the harness may have changed since: same files as a new copy
                    with _scoped(root):
                        return _prepare_files(root, e)

                return work_dir(e), [], [refresh]
        # registered but gone from the disk: make it again below (same path, same branch)
    mode = config.copies_mode(root)
    if mode == "off" and not reg:
        return root, [], []
    if not reg and several_projects(root):
        # ORCH-3008: a workspace that holds several git projects: the helper works in the workspace folder
        # itself (its own files are written there, no question), and only the ticket's empty copy folder is
        # made now: the agent tool allows an extra folder only when it is there at the start. A project gets
        # its copy in that folder when the helper changes it (orch copy make), which also decides whether
        # one is due: another helper may arrive later, or a place under the limit free up (ORCH-6084).
        group, why = _group(root, ticket)
        if group is None:
            _note(root, ticket, why)
        return root, [], []
    if not reg and mode == "together" and not sharedfolder.alive_in(root, root, ticket):
        return root, [], []
    if not reg and count(root, places=True) >= config.copies_max(root):
        n = config.copies_max(root)
        return (
            root,
            [f"{n} separate copies exist already (the most at once), so this works in your own folder."],
            [],
        )
    entry, why = _create(root, ticket)
    if entry is None:
        _note(root, ticket, why)
        return (
            root,
            [],
            [],
        )  # no git (or not possible here): the run works in the project folder
    notes: list[str] = []

    def after() -> list[str]:
        with _scoped(root):  # the slow steps run outside the lock and outside route(): same root
            _note(
                root,
                ticket,
                "copies hold the committed files as they are (line-ending attributes are not applied)",
                "",
            )
            notes.extend(_prepare_files(root, entry))
            notes.extend(_setup(root, ticket, entry))
            mine = (
                ((registry(root).get(ticket) or {}).get("paths") or [entry])
                if "project" in entry
                else [entry]
            )
            for e in mine:
                with contextlib.suppress(Exception):  # a failed write must not stop the start
                    _record_on_ticket(root, ticket, e)
            return notes

    return work_dir(entry), [], [after]


# ================================================================ cleanup (B12)
#
# THE INVARIANT: orch takes a copy folder away only in `_delete_copy`, and only when ALL of these hold:
#   (1) the folder is exactly path_for(this workspace's id, ticket, orch home), resolved and spelled
#       without a link or `..`, and <ws8>/.owner is a plain file naming this workspace's folder;
#   (2) the ticket is done, closed or deleted in the MAIN store (this workspace's .orch/tickets), never
#       decided from the registry, the notes file, `.owner` or the folder alone (an agent can write those);
#   (3) no live run uses it;
#   (4) its work is saved: every change, tracked and untracked (not what git ignores), is committed on
#       branch orch/<ticket> through safegit, and HEAD is verified to BE that branch's tip afterwards.
# Any step before the rename that fails keeps the copy (the clean log and "kept" list say why).
# Done work additionally requires verified ancestry and a completed bring-back state.
# A vanished copy with unmerged Done work keeps its registry entry and branch.
# Nothing is ever plain-deleted while it may hold unsaved work: the folder is first RENAMED into
# <ws8>/.trash/ (atomic, same disk); only the trash, which holds saved work only, is deleted, relative to
# open directories (no link is followed), outside the person's command (a detached `orch copy clean --trash`).
# A workspace that is not there any more (project moved or deleted) is NEVER cleaned automatically: its
# copies are only counted ("orphaned"); a person removes them with a click or `orch copy remove-orphaned`.
# Not kept when a copy goes (said on the dashboard card): files git ignores, the inside of nested
# repositories and submodules (only the link is saved). Large untracked files ARE committed to orch/<ticket>.

REGISTRY_PENDING = Path(".orch") / "run" / "worktrees-pending.json"
BRANCH_DAYS = 14  # unmerged orch/<ticket> branch of a closed ticket: kept this long
SWEEP_BUDGET = 90.0  # seconds of git time for one sweep (orch copy clean, Clean up now)
START_SWEEP_BUDGET = 8.0  # the same when a start triggers it: a start never waits longer
SWEEP_WAIT = 2.0  # how long a sweep waits for the copies lock; busy = skip, the next one does it
TRASH = ".trash"
TRASH_GRACE_HOURS = 24  # a removed copy waits this long in the trash (by orch's own note of the rename)
LOCK_STALE_SECONDS = 600  # an index.lock older than this, in a copy, is a git that was interrupted
_TRASH_NAME = re.compile(r"t_[a-z0-9]{6,16}-[0-9a-f]{8}")
_DONE = ("done", "dropped")


def _log(root: Path, line: str) -> None:
    diag.log("copies.clean", "info", root=root, line=line)


def _want(root: Path, ticket: str) -> Path | None:
    """(1): the one path this workspace's copy of `ticket` can have, or None."""
    try:
        return path_for(addons.workspace_id(root) or "", ticket, addons.home(root))
    except (Refused, OSError, RuntimeError):
        return None


def _same(p: Path, want: Path) -> bool:
    """`p` IS `want`: the same string (no `..`, no link spelled in) and the same place once resolved."""
    try:
        return os.path.abspath(p) == str(want) and p.resolve() == want
    except (OSError, RuntimeError, ValueError):
        return False


def _real(p) -> str:
    """One spelling of a folder: links resolved, case folded where the system folds it."""
    try:
        return os.path.normcase(os.path.realpath(p))
    except (OSError, ValueError, TypeError):
        return ""


def _owned(root: Path, want: Path) -> bool:
    """(1): `<ws8>/.owner` is a plain file (no link) that names this workspace's folder."""
    owner = want.parent / ".owner"
    try:
        if owner.is_symlink() or not owner.is_file():
            return False
        return owner.read_text(encoding="utf-8").strip() == str(root.resolve())
    except (OSError, RuntimeError):
        return False


def _holds_workspace(root: Path, want: Path) -> bool:
    """The workspace folder itself is `want` or inside it (an odd setup): never delete that."""
    try:
        r = root.resolve()
        return r == want or want in r.parents
    except (OSError, RuntimeError):
        return True


def _is_link(p: Path) -> bool:
    """A link, or on Windows a junction (a folder that is another folder)."""
    try:
        if p.is_symlink():
            return True
        st = os.lstat(p)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return True  # cannot tell: treat as a link, i.e. do not delete


def _long(p: str) -> str:
    """Windows: the extended-length form, so paths over 260 characters can be deleted."""
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        full = os.path.abspath(p)
        if full.startswith("\\\\"):  # a share (\\\\server\\share\\...): its long form names UNC, not a drive
            return "\\\\?\\UNC\\" + full[2:]
        return "\\\\?\\" + full
    return p


def _chmod_nofollow(path: str, is_dir: bool) -> None:
    """chmod 0700 of `path` itself through an open descriptor; refuses (OSError) when it is a link."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | (getattr(os, "O_DIRECTORY", 0) if is_dir else 0)
    fd = os.open(path, flags)
    try:
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)


def rmtree_nofollow(top: Path) -> bool:
    """Delete the folder `top` and everything in it; True when it is gone. NEVER follows a link: a link
    inside
    is removed as a link (its target stays), and a `top` that is itself a link (or not a folder) is refused.
    POSIX: relative to open directories (shutil.rmtree's fd walk, which also refuses a top that was swapped
    for a link after any check); Windows: a walk that checks every entry for a reparse point. Callers only
    pass the trash (saved work) or, in tests, a plain folder."""
    if _is_link(top) or not top.is_dir():
        return not top.exists() and not top.is_symlink()
    if os.name != "nt" and shutil.rmtree.avoids_symlink_attacks:

        def fix(func, path, exc):
            # a read-only file or folder: make exactly it (and the folder it is in) writable and try again.
            # chmod through an open descriptor of a thing that is NOT a link (O_NOFOLLOW): a link inside a
            # copy can never make orch change the mode of its target
            if isinstance(exc, PermissionError):
                parent = os.path.dirname(path) or "."
                if os.path.realpath(parent) == os.path.abspath(parent):  # no link anywhere in the path
                    with contextlib.suppress(OSError):
                        _chmod_nofollow(parent, True)
                with contextlib.suppress(OSError):  # a link refuses here: it is removed without any chmod
                    _chmod_nofollow(path, os.path.isdir(path) and not os.path.islink(path))
                with contextlib.suppress(OSError):
                    func(path)

        with contextlib.suppress(OSError):
            if sys.version_info >= (3, 12):
                shutil.rmtree(top, onexc=fix)
            else:
                shutil.rmtree(top, onerror=lambda f, p, ei: fix(f, p, ei[1]))
        return not top.exists() and not top.is_symlink()

    def drop(path: str) -> None:
        try:
            entries = list(os.scandir(_long(path)))
        except OSError:
            return
        for e in entries:
            full = os.path.join(path, e.name)
            try:
                # asked in the long form too: over 260 characters the plain path "cannot be read", which
                # counted as a link, and a folder that deep was never emptied
                if _is_link(Path(_long(full))):
                    try:
                        os.unlink(_long(full))  # the link itself
                    except OSError:
                        os.rmdir(_long(full))  # a Windows junction: the junction, not what it points at
                elif e.is_dir(follow_symlinks=False):
                    drop(full)
                else:
                    try:
                        os.unlink(_long(full))
                    except PermissionError:
                        os.chmod(_long(full), 0o700)
                        os.unlink(_long(full))
            except OSError:
                continue  # locked: the folder stays, a later sweep tries again
        try:
            os.rmdir(_long(path))
        except OSError:
            with contextlib.suppress(OSError):
                os.chmod(_long(path), 0o700)
                os.rmdir(_long(path))

    drop(os.path.abspath(top))
    return not top.exists() and not top.is_symlink()


# ---------------------------------------------------------------- notes: when a copy was kept, branch ages


def _pending(root: Path) -> dict:
    """Local notes only. They NEVER authorize anything: `kept` says why a copy stayed (for people),
    `branches`
    when orch removed a copy (it can only make a branch live longer, never shorter)."""
    try:
        doc = json.loads((root / REGISTRY_PENDING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    doc = doc if isinstance(doc, dict) else {}
    out: dict = {"kept": [], "branches": [], "trash": []}
    for k, key in (("kept", "reason"), ("branches", "branch"), ("trash", "name")):
        for it in doc.get(k) or []:
            if (
                isinstance(it, dict)
                and isinstance(it.get("ticket"), str)
                and _TID.fullmatch(it["ticket"])
                and isinstance(it.get(key), str)
            ):
                out[k].append({**it, "at": it.get("at") if isinstance(it.get("at"), str) else tickets.now()})
    return out


def _save_pending(root: Path, doc: dict) -> None:
    runs._atomic(
        root / REGISTRY_PENDING,
        json.dumps(
            {
                "schema": "orch.worktrees-pending/3",
                "kept": doc["kept"],
                "branches": doc["branches"],
                "trash": doc["trash"],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
    )


def _mark(root: Path, kind: str, ticket: str, **fields) -> None:
    """Record (kept: why a copy stayed; branches: this ticket's copy was removed now); one line per ticket."""
    with contextlib.suppress(OSError, Refused):
        doc = _pending(root)
        mine = [i for i in doc[kind] if i["ticket"] == ticket]
        if kind == "kept" and fields and "bring_back" not in fields:
            if any(i.get("bring_back") for i in mine):
                fields["bring_back"] = True  # a note about the copy never drops the bring-back retention
        if not fields and not mine:
            return
        before = {k: v for k, v in mine[0].items() if k != "at"} if len(mine) == 1 else None
        if fields and before == {"ticket": ticket, **fields}:
            return  # the same note again: no rewrite
        doc[kind] = [i for i in doc[kind] if i["ticket"] != ticket]
        if fields:
            doc[kind].append({"ticket": ticket, "at": tickets.now(), **fields})
        _save_pending(root, doc)


def _trash_note(root: Path, ticket: str, name: str) -> None:
    """orch's own record of WHEN a copy went into the trash (the grace period counts from it, never from
    mtimes an agent can set)."""
    with contextlib.suppress(OSError, Refused):
        doc = _pending(root)
        doc["trash"] = [i for i in doc["trash"] if i["name"] != name]
        doc["trash"].append({"ticket": ticket, "name": name, "at": tickets.now()})
        _save_pending(root, doc)


def _age_days(stamp: str) -> float:
    try:
        t = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        return (datetime.now(UTC) - t).total_seconds() / 86400
    except (ValueError, TypeError):
        return 0.0


# ---------------------------------------------------------------- the checks and the one deletion


def _ticket_closed(root: Path, tid: str) -> bool:
    """(2): the ticket is done, closed (dropped) or not there any more, in THIS workspace's own store. An
    unreadable ticket is NOT closed (keep)."""
    if not tickets.ticket_path(root, tid).exists():
        return True
    try:
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001
        return False
    return isinstance(t, dict) and t.get("status") in _DONE


_COMMON_DIR = ("rev-parse", "--path-format=absolute", "--git-common-dir")


def _common_dir(top: Path) -> Path | None:
    """The project's git folder, which all its copies share (read once in _one_look)."""
    places = getattr(_ctx, "places", None)
    key = ("common", str(top))
    if places is not None and key in places:
        return places[key]
    rc, out, _ = _git([*_COMMON_DIR], top, read_only=True, filters=False)
    if rc != 0 or not out:
        return None
    common = Path(out).resolve()
    if places is not None:
        places[key] = common
    return common


def _is_our_worktree(top: Path, want: Path) -> bool:
    """`want` is a git worktree of THE repository at `top` (its .git is a file, and its common git folder is
    top's): only then is git asked anything inside it. Without this, a folder below an orch home that sits
    inside some other repository would answer git questions (and take a commit) for that other repository."""
    try:
        if not (want / ".git").is_file() or (want / ".git").is_symlink():
            return False
        rc, out, _ = _git([*_COMMON_DIR, "--show-toplevel"], want, read_only=True, filters=False)
        got = out.splitlines()
        if rc != 0 or len(got) != 2 or not got[0]:
            return False
        common = _common_dir(top)
        return common is not None and Path(got[0]).resolve() == common and Path(got[1]).resolve() == want
    except (OSError, RuntimeError):
        return False


def _gitdir_of(want: Path) -> Path | None:
    """The copy's own git folder, from its `.git` file ("gitdir: <path>")."""
    try:
        f = want / ".git"
        if f.is_symlink() or not f.is_file():
            return None
        line = f.read_text(encoding="utf-8").strip()
        if not line.startswith("gitdir:"):
            return None
        g = Path(line.split(":", 1)[1].strip())
        return Path(os.path.abspath(g if g.is_absolute() else want / g))
    except (OSError, ValueError, RuntimeError):
        return None


def _stale_index_lock(want: Path) -> Path | None:
    """<copy's git folder>/index.lock when it is a plain file older than LOCK_STALE_SECONDS: a git that was
    killed in the middle (no git runs that long)."""
    g = _gitdir_of(want)
    if g is None:
        return None
    lock = g / "index.lock"
    try:
        st = os.lstat(lock)
        if not stat_is_file(st) or time.time() - st.st_mtime < LOCK_STALE_SECONDS:
            return None
        return lock
    except OSError:
        return None


def stat_is_file(st) -> bool:

    return stat.S_ISREG(st.st_mode)


INTERRUPTED = "git was interrupted"
SAVE_MIN_SECONDS = 5.0  # a save (add + commit) starts only with this much of a sweep's budget left


@contextlib.contextmanager
def _no_deadline():
    """git calls that write run with their own timeout, never capped by the budget's remainder."""
    before = getattr(_ctx, "deadline", None)
    _ctx.deadline = None
    try:
        yield
    finally:
        _ctx.deadline = before


def _clean_status(want: Path) -> bool | None:
    rc, out, _ = _git(["status", "--porcelain", "-z"], want, read_only=True, strip=False)
    return None if rc != 0 else not out


def _save_leftovers(want: Path, ticket: str, main_top: Path | None = None) -> tuple[bool, str]:
    """(4): commit what is in the copy to orch/<ticket> (no hooks, no signing, identity orch) and verify
    that
    HEAD is that branch's tip and nothing is left uncommitted. Never commits onto another branch or a
    detached
    HEAD (a detached HEAD sitting exactly on the tip is put back on the branch first). Call only after
    _is_our_worktree. Returns (saved, why not); never raises (one broken copy never stops a sweep).
    `main_top`: the git top of the project the work goes back to, given only for work that goes back (a
    Done ticket of THIS workspace): then committed conflict markers against it keep the copy for the agent.
    Never derived here: an orphan copy belongs to another project, a dropped ticket is never merged."""
    try:
        return _save_leftovers_inner(want, ticket, main_top)
    except (OSError, ValueError, Refused) as e:
        return False, str(e) or "git could not read the copy's state"


def _save_leftovers_inner(want: Path, ticket: str, main_top: Path | None) -> tuple[bool, str]:
    if _copy_conflict(want):
        return False, CONFLICT_PENDING
    ref = f"refs/heads/orch/{ticket}"
    cur, head, tip = _copy_at(want, ref)
    top = main_top if main_top is not None and _is_our_worktree(main_top, want) else None
    project = _bb_read(top, ["rev-parse", "HEAD"]) if top is not None else None
    looked_at = tip
    if top is not None:
        looked_at = tip or _bb_read(top, ["rev-parse", "--verify", ref])
        if _committed_conflict(top, looked_at, project):
            return False, CONFLICT_PENDING
    if cur != ref:
        if cur:
            return False, f"the copy is on branch {cur.removeprefix('refs/heads/')}, not orch/{ticket}"
        if not (head and head == tip):
            return False, f"the copy is not on branch orch/{ticket} (detached somewhere else)"
        rc, _, _ = _git(["symbolic-ref", "HEAD", ref], want, filters=False)
        if rc != 0:
            return False, "the copy could not be put back on its branch"
    interrupted = f"{INTERRUPTED} (a stale index.lock): use Try again"
    clean = _clean_status(want)
    if clean is None:
        return False, interrupted if _stale_index_lock(want) else "git could not read the copy's state"
    if not clean:
        # A write is never cut short by what is left of a sweep's budget (a killed add or commit leaves an
        # index.lock that needs a person): it starts only with some budget left, then runs with its own
        # timeout (the sweep may overrun its budget by that much).
        deadline = getattr(_ctx, "deadline", None)
        if deadline is not None and deadline - time.monotonic() < SAVE_MIN_SECONDS:
            return False, "saving needs more time; the next sweep will try again"
        msg = f"orch: {ticket} (saved when the copy was removed)"
        with _no_deadline():
            rc, _, err = _git(["add", "-A"], want, GIT_ADD_TIMEOUT)
            if rc == 0:
                rc2, _, err = _git(
                    ["commit", "-q", "--no-verify", "-m", msg], want, GIT_ADD_TIMEOUT, identity=True
                )
        if rc != 0:
            if _stale_index_lock(want):
                return False, interrupted
            return False, f"git could not add the copy's files ({err.splitlines()[-1] if err else rc})"
        rc = rc2
        if rc != 0:
            if _stale_index_lock(want):
                return False, interrupted
            return False, f"git could not save the copy's changes ({err.splitlines()[-1] if err else rc})"
        _, head, tip = _copy_at(want, ref)
        clean = _clean_status(want)
        if top is not None:  # saving can take a while: the project may have moved on
            project = _bb_read(top, ["rev-parse", "HEAD"])
    if not (head and head == tip) or clean is not True:
        return False, f"the saved changes are not on branch orch/{ticket}"
    if top is not None and head != looked_at and _committed_conflict(top, head, project):
        return False, CONFLICT_PENDING
    return True, ""


def _forget_agent_traces(entry: dict, want: Path) -> None:
    """The agent tools' conversation folder and trust entry for this copy (exact paths of THIS copy)."""
    folders = [want]
    with contextlib.suppress(Refused, OSError, RuntimeError, KeyError):
        w = work_dir({**entry, "path": str(want)})
        if w != want:
            folders.append(Path(os.path.abspath(w)))
    for name in adapters.builtin_names():
        for f in folders:
            with contextlib.suppress(Exception):
                adapters.forget_folder(name, f, want.parent)


def _delete_branch(top: Path | None, ticket: str, force: bool = False) -> bool:
    """`branch -d orch/<ticket>` (merged into the project's current commit); -D only for the 14-day rule.
    True when the branch is gone (or was never there). The name is built here from the ticket id."""
    if top is None:
        return False
    if _unmerged_done_work(getattr(_ctx, "root", None) or top, ticket):
        return False
    branch = f"orch/{ticket}"
    rc, _, _ = _git(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], top, read_only=True, filters=False
    )
    if rc != 0:
        return True
    rc, _, _ = _git(["branch", "-D" if force else "-d", "--", branch], top, filters=False)
    return rc == 0


def _to_trash(want: Path, ticket: str) -> Path | None:
    """Move the verified folder into <ws8>/.trash/<ticket>-<random> (a rename: atomic, same disk, nothing is
    deleted). None when it cannot be moved (Windows: a locked file): the copy then stays where it is."""
    trash = want.parent / TRASH
    try:
        if trash.is_symlink():
            return None
        trash.mkdir(exist_ok=True)
        dest = trash / f"{ticket}-{secrets.token_hex(4)}"
        os.rename(want, dest)
        return dest
    except OSError:
        return None


def _delete_copy(root: Path, ticket: str, reason: str, top: Path | None, entry: dict | None = None) -> str:
    """THE function every removal goes through (see the invariant above). Returns "removed" or "kept:
    <why>".
    `reason` (done, closed, sweep, orphan) is only for the log. Never raises."""
    try:
        res = _delete_copy_inner(root, ticket, top, entry or {})
    except Exception as e:  # noqa: BLE001 - fail closed
        res = f"kept: {e}"
    # The rename is the removal boundary. Later git/trace cleanup can fail, but
    # cannot turn a vanished closed copy back into a kept registry entry.
    want = _want(root, ticket)
    if want is not None and _ticket_closed(root, ticket) and not _unmerged_done_work(root, ticket):
        try:
            want.lstat()
        except FileNotFoundError:
            res = "removed"
        except OSError:
            pass  # unreadable is not missing
    if res == "removed":
        _mark(root, "kept", ticket)
        _log(root, f"{ticket}: removed ({reason})")
    else:
        _mark(root, "kept", ticket, reason=res.removeprefix("kept: "), stale_lock=INTERRUPTED in res)
        _log(root, f"{ticket}: {res} ({reason})")
    return res


def _delete_copy_inner(root: Path, ticket: str, top: Path | None, entry: dict) -> str:
    want = _want(root, ticket)
    if want is None or not _owned(root, want) or _holds_workspace(root, want):
        return "kept: not this workspace's copy"
    if not _ticket_closed(root, ticket):  # (2) the main store decides
        return "kept: its ticket is not done or closed"
    if _alive_here(root, ticket):  # (3)
        return "kept: a helper is still working in it"
    done = False
    if tickets.ticket_path(root, ticket).exists():
        t = tickets.load(root, ticket)
        back = t.get("work", {}).get("bring_back", {})
        done = t.get("status") == "done"
        if done and back.get("state") not in ("merged", "none"):
            return "kept: " + (back.get("reason") or "changes are waiting to come back")
    if os.path.lexists(want):
        if _is_link(want) or not want.is_dir():
            return "kept: not a folder"
        if top is None:
            return "kept: git is not available right now"
        if not _is_our_worktree(top, want):
            return "kept: git could not confirm it is a copy of this project"
        # (4); the conflict check against the project only for work that goes back (never for dropped)
        ok, why = _save_leftovers(want, ticket, top if done else None)
        if not ok:
            return f"kept: {why}"
        if _unmerged_done_work(root, ticket):
            return "kept: changes are waiting to come back"
        moved = _to_trash(want, ticket)
        if moved is None:
            return "kept: it could not be moved away (a file is in use?)"
        _trash_note(root, ticket, moved.name)
        _mark(root, "branches", ticket, branch=f"orch/{ticket}")
    if _unmerged_done_work(root, ticket):
        return "kept: changes are waiting to come back"
    if top is not None:
        _git(["worktree", "prune"], top, filters=False)  # its folder is gone from where git knew it
    if not _delete_branch(top, ticket):
        _mark(root, "branches", ticket, branch=f"orch/{ticket}")
    else:
        _mark(root, "branches", ticket)
    _forget_agent_traces(entry or {"path": str(want), "sub": ""}, want)
    return "removed"


def _top_of(root: Path) -> Path | None:
    places = getattr(_ctx, "places", None)
    key = ("top", str(root))
    if places is not None and key in places:
        return places[key]
    repo = _repo(root)
    if repo is None:
        return None  # never remembered: git may answer the next time
    if places is not None:
        places[key] = repo[0]
    return repo[0]


def _drop_entry(root: Path, ticket: str, keep: list[dict]) -> None:
    reg = registry(root)
    if ticket in reg:
        if keep:
            reg[ticket]["paths"] = keep
        else:
            del reg[ticket]
        _save_registry(root, reg)


def _remove_locked(
    root: Path, ticket: str, top: Path | None | bool = False, reason: str = "closed"
) -> list[str]:
    """remove() with the copies lock already held. Returns one line per thing that was kept."""
    if not isinstance(ticket, str) or not _TID.fullmatch(ticket):
        return [f"'{ticket}' is not a ticket id"]
    ent = registry(root).get(ticket)
    paths = (ent or {}).get("paths") or []
    if not paths:
        return []
    from orch import copyfiles

    copyfiles.gather(root, ticket)  # ORCH-4726: ticket files made in the copy stay on the ticket
    if _is_multi(paths):
        return _remove_multi(root, ticket, paths, reason)
    if top is False:
        top = _top_of(root)
    want = _want(root, ticket)
    keep: list[dict] = []
    notes: list[str] = []
    for e in paths:
        if want is None or not _same(Path(e["path"]), want):
            notes.append(f"{ticket}: dropped a saved copy line that is not this ticket's copy folder")
            continue  # a forged or foreign line: dropped from the list, its path is never touched
        res = _delete_copy(root, ticket, reason, top, e)
        if res != "removed":
            keep.append(e)
            notes.append(f"{ticket}: {res}")
    _drop_entry(root, ticket, keep)
    return notes


# A copy of several projects (see _create_multi) goes through _remove_multi only. Each project's copy needs
# (1)-(3) of THE INVARIANT for the ticket's copy folder, the line's path exactly <copy folder>/<project>, a
# git project at <workspace>/<project> that confirms the copy is its worktree, and (4') nothing lost:
# everything in the copy committed and its commit on a branch; the copy is then RENAMED into <ws8>/.trash
# (files git ignores wait there a day, as for a single-project copy). The branch orch/<ticket> goes only
# when its commits are on another branch, remote branch or tag too (pushed or merged; never decided from
# the registry, which agents can write); otherwise it stays. The copy folder
# itself goes (to the trash) only when nothing but orch's own files and links is left in it.


def _held_elsewhere(top: Path, commit: str, exclude: str = "") -> bool:
    """`commit` is on a branch, remote branch or tag of the project other than `exclude`."""
    rc, out, _ = _git(
        [
            "for-each-ref",
            "--contains",
            commit,
            "--format=%(refname)",
            "refs/heads/",
            "refs/remotes/",
            "refs/tags/",
        ],
        top,
        read_only=True,
    )
    return rc == 0 and any(r.strip() and r.strip() != exclude for r in out.splitlines())


def _remove_project_copy(root: Path, ticket: str, name: str, copy: Path, entry: dict) -> str:
    """ "removed" or "kept: <why>" for one project's copy (the comment above). Never raises."""
    try:
        d = root / name
        repo = None if _is_link(d) or not d.is_dir() else _repo(d)
        if repo is None or repo[1] != "":
            return "kept: its project in the workspace is not a git project right now"
        top = repo[0]
        if os.path.lexists(copy):
            if _is_link(copy) or not copy.is_dir():
                return "kept: not a folder"
            if not _is_our_worktree(top, copy):
                return "kept: git could not confirm it is a copy of this project"
            rc, changed, _ = _git(["status", "--porcelain", "--untracked-files=all"], copy, read_only=True)
            if rc != 0:
                return "kept: git could not read the copy"
            if changed:
                return "kept: it has changes that are not committed"
            rc, head, _ = _git(
                ["rev-parse", "--verify", "HEAD^{commit}"], copy, read_only=True, filters=False
            )
            if rc != 0:
                return "kept: git could not read the copy"
            on_branch = _git(["symbolic-ref", "-q", "HEAD"], copy, read_only=True, filters=False)[0] == 0
            if not on_branch and not _held_elsewhere(top, head):
                return "kept: its last commit is on no branch"
            # into the trash (a rename: files git ignores wait there a day too), then git forgets the copy
            moved = _project_to_trash(copy, ticket)
            if moved is None:
                return "kept: it could not be moved away (a file is in use?)"
            _trash_note(root, ticket, moved.name)
            _git(["worktree", "prune"], top, filters=False)
        branch = f"refs/heads/orch/{ticket}"
        rc, tip, _ = _git(["rev-parse", "--verify", "--quiet", branch], top, read_only=True, filters=False)
        if rc == 0:
            if _held_elsewhere(top, tip, exclude=branch):  # never decided from the (writable) registry
                _git(["branch", "-D", "--", f"orch/{ticket}"], top, filters=False)
            else:
                _log(root, f"{ticket}: {name}: branch orch/{ticket} kept, its commits are on no other branch")
        return "removed"
    except Exception as e:  # noqa: BLE001 - fail closed
        return f"kept: {e}"


def _project_to_trash(copy: Path, ticket: str) -> Path | None:
    """Like _to_trash, into the same <ws8>/.trash (the copy sits one folder deeper, in the copy folder)."""
    trash = copy.parent.parent / TRASH
    try:
        if trash.is_symlink():
            return None
        trash.mkdir(exist_ok=True)
        dest = trash / f"{ticket}-{secrets.token_hex(4)}"
        os.rename(copy, dest)
        return dest
    except OSError:
        return None


def _drop_group(root: Path, ticket: str, group: Path) -> str:
    """The copy folder once its project copies are gone: to the trash when only orch's own files and the
    links to the workspace are left in it, else kept. "removed" or "kept: <why>"."""
    if not os.path.lexists(group):
        return "removed"
    if _is_link(group) or not group.is_dir():
        return "kept: not a folder"
    from orch import skills

    own = (
        _own_names(root)
        | set(_rule_names(root))
        | {PurePosixPath(w).parts[0] for w in skills._skill_places(root)}
    )
    try:
        for e in os.scandir(group):
            p = Path(e.path)
            if _is_link(p) and os.readlink(p) == str(root / e.name):
                continue  # a link orch made to the workspace's own entry (never followed when removed)
            if e.name in own:
                continue
            return f"kept: the copy folder holds other files ({e.name}); look at it and remove it by hand"
    except OSError as e:
        return f"kept: {e.strerror or type(e).__name__}"
    moved = _to_trash(group, ticket)
    if moved is None:
        return "kept: it could not be moved away (a file is in use?)"
    _trash_note(root, ticket, moved.name)
    _forget_agent_traces({"path": str(group), "sub": ""}, group)
    return "removed"


def _remove_multi(root: Path, ticket: str, paths: list[dict], reason: str) -> list[str]:
    """_remove_locked for a copy of several projects. One line per thing that was kept."""
    group = _want(root, ticket)
    if group is None or not _owned(root, group) or _holds_workspace(root, group):
        return [f"{ticket}: kept: not this workspace's copy"]
    if not _ticket_closed(root, ticket):
        return [f"{ticket}: kept: its ticket is not done or closed"]
    if _alive_here(root, ticket):
        return [f"{ticket}: kept: a helper is still working in it"]
    keep: list[dict] = []
    notes: list[str] = []
    for e in paths:
        name = e["project"]
        if not _same(Path(e["path"]), group / name):
            notes.append(f"{ticket}: dropped a saved copy line that is not this ticket's copy folder")
            continue  # a forged or foreign line: dropped from the list, its path is never touched
        res = _remove_project_copy(root, ticket, name, group / name, e)
        if res != "removed":
            keep.append(e)
            notes.append(f"{ticket}: {name}: {res}")
    if not keep:
        res = _drop_group(root, ticket, group)
        if res != "removed":
            notes.append(f"{ticket}: {res}")
    _drop_entry(root, ticket, keep)
    if keep:
        _mark(root, "kept", ticket, reason="; ".join(n.split(": ", 1)[1] for n in notes))
    else:
        _mark(root, "kept", ticket)
    _log(root, f"{ticket}: " + ("; ".join(notes) or "removed") + f" ({reason})")
    return notes


def remove(root: Path, ticket: str, wait: float = 10.0) -> list[str]:
    """Take back the copy of `ticket` (B13 calls this once the changes are added): only when the
    invariant holds,
    else the copy stays and the notes say why. Never raises. The folder is moved to the trash; a detached
    `orch copy clean --trash` empties it."""
    try:
        with _scoped(root), runs.locked(root, LOCK_ID, wait=wait):
            before = getattr(_ctx, "deadline", None)
            _ctx.deadline = time.monotonic() + SWEEP_BUDGET
            try:
                notes = _remove_locked(root, ticket)
            finally:
                _ctx.deadline = before
    except Exception as e:  # noqa: BLE001
        notes = [f"{ticket}: the copy was not removed now ({e})"]
    spawn_trash_clean(root)
    return notes


def _has_work(root: Path, ticket: str) -> bool:
    if ticket in registry(root):
        return True
    with _scoped(root):
        return _git(["rev-parse", "--verify", f"refs/heads/orch/{ticket}"], root, read_only=True)[0] == 0


def on_closed(root: Path, ticket: str) -> None:
    try:
        # Existence reads precede the first Done action; never create a Need for a ticket without a copy.
        if _has_work(root, ticket):
            if _multi_ticket(root, ticket):  # handed over by pull request: nothing to bring back
                remove(root, ticket, wait=SWEEP_WAIT)
                return
            if tickets.load(root, ticket).get("status") == "done":
                # "Mark Done" stays cheap: it only judges the tip recorded when the review began (no save, no
                # merge). The bring-back itself runs in the detached sweep, never inside the person's click.
                with contextlib.suppress(OSError, ValueError, Refused):
                    _record_done_tip(root, ticket)
                schedule_sweep(root)
                return
            remove(root, ticket, wait=SWEEP_WAIT)
    except Exception:  # noqa: BLE001 - keep on any failure
        pass


def _merged_pull(t: dict) -> bool:
    return any(isinstance(r, dict) and r.get("status") == "merged" for r in t.get("refs") or [])


def new_round(root: Path, ticket: str) -> None:
    """ORCH-7040: a closed ticket is about to start again. Its copy goes the regular way first (remove: only
    what is saved elsewhere), so the next copy is a new one from the newest version. A branch that is still
    there although the ticket's pull request was merged (a squash leaves its own commits) is set aside under
    `orch-before/<ticket>-<n>`: nothing is deleted, and nobody goes on on a merged branch. Without a merged
    pull request the branch stays: its work is not in yet. Never raises: the helper is told the same in words
    (again.NEW_ROUND)."""
    try:
        t = tickets.load(root, ticket)
        if t.get("status") not in _DONE:
            return
        if _has_work(root, ticket) or _had_project_copy(root, ticket):
            remove(root, ticket, wait=SWEEP_WAIT)
        if not _merged_pull(t):
            return
        with _scoped(root), runs.locked(root, LOCK_ID, wait=SWEEP_WAIT):
            own = _repo(root)
            tops = [own[0]] if own else [top for _, top, _ in _projects(root)[0]]
            if ticket in registry(root):
                return  # its copy is still there (unsaved work): never renamed under it
            for top in tops:
                _set_aside(top, ticket)
    except Exception as e:  # noqa: BLE001 - a start never fails on an old branch
        _log(root, f"{ticket}: its earlier branch was not set aside ({e})")


def note_start(root: Path, ticket: str, mid: str) -> None:
    """ORCH-7040: what the ticket's branch holds as the message `mid` starts it again, in the signed store:
    Undo compares it (made_since). Never raises."""
    with contextlib.suppress(Exception):
        if not _has_work(root, ticket):
            return _copy_authority(root, ticket, lambda r: r.pop("again", None)) and None
        with _scoped(root):
            top = _top_of(root)
            tip = _branch_tip(top, ticket) if top is not None else None
            clean = tip is not None and _copy_holds_tip(root, top, ticket, tip)
            _copy_authority(root, ticket, lambda r: r.update(again={"id": mid, "tip": tip, "clean": clean}))


CHANGED = "the helper changed files"
NOT_KNOWN = "orch can't tell whether the helper changed files"


def made_since(root: Path, ticket: str, mid: str) -> str:
    """Did the files of this ticket's copy or branch change since the message `mid` started it again? Nobody
    looked at that, so the ticket does not go back to Review or Done over it. "" when nothing did, else why not
    in words; what cannot be compared is never "nothing". A ticket without a copy and a branch of its own has
    nothing to compare."""
    try:
        with _scoped(root):
            top, known_copy = _top_of(root), ticket in registry(root)
            if top is None:  # several projects: a copy of theirs has no one tip to compare
                return NOT_KNOWN if known_copy else ""
            name = f"refs/heads/orch/{ticket}"
            rc, found, _ = _git(["for-each-ref", "--format=%(objectname)", name], top, read_only=True)
            if rc != 0:
                return NOT_KNOWN
            tip = found.strip() or None
            if tip is None:
                return NOT_KNOWN if known_copy else ""
            known = _copy_authority(root, ticket).get("again") or {}
            if known.get("id") == mid:
                if tip != known.get("tip"):
                    return CHANGED
                if known.get("clean") is not True:
                    return NOT_KNOWN  # it held unsaved work already as the message came
            else:  # a new branch since: only commits that stand elsewhere too
                others = ["--not", f"--exclude={name}", "--all"]
                rc, n, _ = _git(["rev-list", "--count", tip, *others], top, read_only=True)
                if rc != 0:
                    return NOT_KNOWN
                if n.strip() != "0":
                    return CHANGED
            return "" if _copy_holds_tip(root, top, ticket, tip) else CHANGED
    except Exception:  # noqa: BLE001 - not known is not "nothing"
        return NOT_KNOWN


def _set_aside(top: Path, ticket: str) -> None:
    def there(name: str) -> bool:
        ref = f"refs/heads/{name}"
        return _git(["show-ref", "--verify", "--quiet", ref], top, read_only=True)[0] == 0

    if not there(f"orch/{ticket}"):
        return
    n = next(n for n in range(1, 1000) if not there(f"orch-before/{ticket}-{n}"))
    _git(["branch", "-m", f"orch/{ticket}", f"orch-before/{ticket}-{n}"], top)


def _withdraw_waiting(root: Path, ticket: str) -> None:
    """A Done ticket was opened again: "its work waits to be brought back" was the answer to that Done, and
    the ticket no longer says it (Home showed "Apply the changes?" for a ticket in work, and the click was
    refused: only a Done ticket's work is brought back). The next Done is judged anew. What keeps the copy
    and its branch does not change: the local note that this work waits stays (_unmerged_done_work)."""
    back = (tickets.load(root, ticket).get("work") or {}).get("bring_back") or {}
    if back.get("state") != "waiting":
        return
    _mark(  # written first: the work is never without a record that it waits
        root,
        "kept",
        ticket,
        reason=str(back.get("reason") or ""),
        reason_code=str(back.get("reason_code") or "waiting"),
        bring_back=True,
    )

    def fn(t: dict):
        work = t.get("work")
        now = work.get("bring_back") if isinstance(work, dict) else None
        if not isinstance(now, dict) or now.get("state") != "waiting" or t.get("status") in _DONE:
            return tickets.NO_WRITE
        del work["bring_back"]

    tickets.apply_op(root, ticket, fn, by=tickets.SYSTEM)


def on_status(root: Path, ticket: str, before: str | None, after: str | None) -> None:
    """A status change that starts or ends a review round (tickets.apply_op calls it after the ticket lock is
    released; never raises). Any change forgets the tip recorded for an earlier review; entering Review
    records the one shown now; leaving Done (reopened for more work) forgets the whole finished round."""
    if before == "done" and after not in _DONE:
        with contextlib.suppress(Exception):
            _withdraw_waiting(root, ticket)
    try:
        if not _has_work(root, ticket) or _multi_ticket(root, ticket):
            return
        with _scoped(root):

            def forget(r):
                for k in ROUND_KEYS if before == "done" else REVIEW_KEYS:
                    r.pop(k, None)
                if before == "done":
                    r["done_round"] = int(r.get("done_round") or 0) + 1  # leaving Done ends that Done's round

            if before == "done":
                # a reopen must not interleave with a running bring-back (it re-checks the status)
                try:
                    with runs.locked(root, LOCK_ID, wait=SWEEP_WAIT):
                        _copy_authority(root, ticket, forget)
                except Exception:  # noqa: BLE001 - busy for long: forget anyway, the merge re-checks the status
                    _copy_authority(root, ticket, forget)
            else:
                _copy_authority(root, ticket, forget)
            if after == "review":
                with runs.locked(root, LOCK_ID, wait=SWEEP_WAIT):
                    _record_review_locked(root, ticket)
    except Exception:  # noqa: BLE001 - no review tip is the safe side (the Done then needs an approval)
        pass


def on_run_ended(root: Path, tid: str) -> None:
    # A run that ends while its ticket is in Review: what is in the copy now is what the person reviews,
    # unless a tip was recorded in this round already (that one is kept, or forgotten when the branch moved).
    from orch import copyfiles

    copyfiles.gather(root, tid)  # ORCH-4726: ticket files made in the copy show on the ticket
    with contextlib.suppress(Exception):
        if (
            tickets.load(root, tid).get("status") == "review"
            and _has_work(root, tid)
            and not _multi_ticket(root, tid)
        ):
            with _scoped(root), runs.locked(root, LOCK_ID, wait=SWEEP_WAIT):
                _record_review_locked(root, tid, new_round=False)
    schedule_sweep(root)


# ---------------------------------------------------------------- the trash (saved work only)


def _parse_at(stamp: str) -> float | None:
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except (ValueError, TypeError):
        return None


def _changed_since(top: Path, since: float, cap: int = 100_000) -> bool:
    """Some file or folder below `top` was modified after `since` (a capped walk of lstat times, no links
    followed). Too big to tell counts as changed: nothing is deleted on a guess."""
    seen = 0
    stack = [str(top)]
    while stack:
        cur = stack.pop()
        try:
            for e in os.scandir(cur):
                seen += 1
                if seen > cap:
                    return True
                if e.stat(follow_symlinks=False).st_mtime > since + 2:
                    return True
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
        except OSError:
            return True
    return False


def _forget_trash_notes(root: Path, trash: Path) -> None:
    """Drop orch's notes about trash folders that are not there any more (a person looked at a folder that
    "changed after being saved" and deleted it by hand): the note would be counted for ever. A note is
    written only after its folder was moved in, so one without a folder is never a move in progress."""
    with contextlib.suppress(OSError, Refused):
        doc = _pending(root)
        there = [
            i for i in doc["trash"] if _TRASH_NAME.fullmatch(i["name"]) and os.path.lexists(trash / i["name"])
        ]
        if len(there) != len(doc["trash"]):
            doc["trash"] = there
            _save_pending(root, doc)


def _empty_trash_in(root: Path, wsdir: Path, deadline: float, grace: bool = True) -> bool:
    """Delete what is in <wsdir>/.trash (renamed copies whose work is saved on its branch). Only direct
    children named <ticket>-<8 hex>, never a link. With `grace` (every automatic run): an entry is
    deleted only TRASH_GRACE_HOURS after the rename recorded in orch's own note (an entry without a
    note starts its grace now), and never when anything in it changed after the rename (a process orch
    did not know, such as a dev server, wrote into it): that one stays, flagged for a person. Without
    `grace` (a person chose to remove copies of a project that is gone) it is deleted at once. True
    when the trash is empty."""
    trash = wsdir / TRASH
    if not trash.exists():
        if grace:
            if grace:  # this workspace's own trash: another one's says nothing about the notes kept here
                _forget_trash_notes(root, trash)
        return True
    if _is_link(trash) or not trash.is_dir():
        return False
    left = False
    try:
        names = sorted(e.name for e in os.scandir(trash))
    except OSError:
        return False
    if grace:
        _forget_trash_notes(root, trash)
    doc = _pending(root) if grace else None
    notes = {i["name"]: i for i in doc["trash"]} if doc else {}
    dirty = False
    for name in names:
        c = trash / name
        if not _TRASH_NAME.fullmatch(name) or _is_link(c) or not c.is_dir():
            left = True
            continue
        if grace:
            n = notes.get(name)
            at = _parse_at(n["at"]) if n else None
            if n is None or at is None:
                doc["trash"] = [i for i in doc["trash"] if i["name"] != name] + [
                    {"ticket": name.split("-")[0], "name": name, "at": tickets.now()}
                ]
                dirty = left = True
                continue
            if time.time() - at < TRASH_GRACE_HOURS * 3600:
                left = True
                continue
            if _changed_since(c, at):
                if not n.get("changed"):
                    n["changed"] = True
                    dirty = True
                left = True
                continue
        if time.monotonic() > deadline or not rmtree_nofollow(c):
            left = True
        elif grace:
            doc["trash"] = [i for i in doc["trash"] if i["name"] != name]
            dirty = True
    if dirty:
        with contextlib.suppress(OSError, Refused):
            _save_pending(root, doc)
    return not left


def empty_trash(root: Path, budget: float = 300.0) -> bool:
    """Empty this workspace's trash (explicit `orch copy clean --trash`, run detached). Never raises."""
    try:
        d = copies_dir(root)
        if d is None or not d.is_dir() or _is_link(d) or not _owned(root, d / "t_x000000"):
            return False
        return _empty_trash_in(root, d, time.monotonic() + budget)
    except Exception:  # noqa: BLE001
        return False


def _spawn_clean(root: Path, flag: str) -> None:
    """Run `orch copy clean <flag>` detached, from a neutral folder, with -I -P (nothing planted in the
    workspace is imported) and the workspace named by ORCH_ROOT."""
    if os.environ.get("ORCH_NO_DETACHED_CLEAN"):
        return
    from orch import procs

    # a neutral folder that holds neither the workspace nor ORCH_HOME (orch distrusts an ORCH_HOME inside the
    # current folder, so the home itself is no place to run from)
    neutral = Path(os.path.realpath(tempfile.gettempdir()))
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["ORCH_ROOT"] = str(root)
    procs.background_start(  # False = not now (busy, budget used up): the next cleanup takes it along
        root,
        procs.orch_python_argv("copy", "clean", flag),
        cwd=neutral,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt",
    )


def spawn_trash_clean(root: Path) -> None:
    """Empty the trash in a detached process, so a big folder never delays the person's command."""
    try:
        d = copies_dir(root)
        if d is not None and (d / TRASH).is_dir():
            _spawn_clean(root, "--trash")
    except Exception:  # noqa: BLE001
        pass


def _holds_copies(d: Path) -> bool:
    """The copies folder `d` holds something a cleanup could take: anything but orch's own `.owner` file and
    an empty trash (both stay for as long as the workspace uses copies)."""
    for e in os.scandir(d):
        if e.name == ".owner":
            continue
        if e.name == TRASH and e.is_dir(follow_symlinks=False) and not any(True for _ in os.scandir(e.path)):
            continue
        return True
    return False


def schedule_sweep(root: Path) -> None:
    """Schedule cleanup without holding up starts, including branches whose copies vanished."""
    try:
        d = copies_dir(root)
        pending = (
            (d is not None and d.is_dir() and _holds_copies(d))
            or any(_pending(root).values())
            or bool(registry(root))  # a listed copy whose folder is somewhere else (the old place) or gone
        )
        if not pending:
            with _scoped(root):
                rc, refs, _ = _git(
                    ["for-each-ref", "--format=%(refname:short)", "refs/heads/orch/"], root, read_only=True
                )
            pending = rc == 0 and any(_TID.fullmatch(n.removeprefix("orch/")) for n in refs.splitlines())
        if pending:
            _spawn_clean(root, "--background")
    except Exception:  # noqa: BLE001
        pass


def _out_of_time(deadline: float) -> bool:
    return time.monotonic() > deadline


def _sweep_registry(root: Path, top, deadline: float, notes: list[str]) -> None:
    """(1) registry entries whose ticket is done, closed or missing."""
    candidates = set(registry(root))
    if top:
        rc, names, _ = _git(
            ["for-each-ref", "--format=%(refname:short)", "refs/heads/orch/"], top, read_only=True
        )
        if not rc:
            candidates.update(
                n.removeprefix("orch/") for n in names.splitlines() if _TID.fullmatch(n.removeprefix("orch/"))
            )
    for tid in candidates:
        if _out_of_time(deadline):
            notes.append("time box reached")
            return
        try:
            if _ticket_closed(root, tid):
                if tickets.ticket_path(root, tid).exists():
                    _bring_back_locked(root, tid)
                    if _out_of_time(deadline):
                        # the bring-back used up the time box: the removal is not started with 1 s per git
                        # call (a killed git leaves a lock file a person has to clear); the next sweep does it
                        notes.append("time box reached")
                        return
                notes += _remove_locked(root, tid, top, "sweep")
        except Exception as e:  # noqa: BLE001 - one broken ticket never stops the others (it is kept)
            notes.append(f"{tid}: kept: {e}")


def _sweep_orphans(root: Path, top, deadline: float, notes: list[str]) -> None:
    """(2) folders in <home>/worktrees/<ws8>/ that no registry line names. Through the same single function:
    its ticket must be done/closed in the main store (an orphan of an open ticket is kept and only logged)."""
    d = copies_dir(root)
    if d is None or not d.is_dir() or _is_link(d):
        return
    known = set(registry(root))
    try:
        names = sorted(n.name for n in os.scandir(d))
    except OSError:
        return
    for name in names:
        if _out_of_time(deadline):
            notes.append("time box reached")
            return
        if name in known or not _TID.fullmatch(name):
            continue
        want = _want(root, name)
        if want is None or not _same(d / name, want) or not os.path.lexists(want):
            continue
        if top is None and not os.path.lexists(
            want / ".git"
        ):  # ORCH-3008: a copy folder with no project copy
            if not _owned(root, want) or _holds_workspace(root, want):
                continue
            if not _ticket_closed(root, name) or _alive_here(root, name):
                continue
            res = _drop_group(root, name, want)
            if res != "removed":
                notes.append(f"{name}: copy folder: {res}")
            continue
        res = _delete_copy(root, name, "orphan", top, {"path": str(want), "sub": ""})
        if res != "removed":
            notes.append(f"{name}: orphan copy folder: {res}")


def _tip_age_days(top: Path, ticket: str) -> float | None:
    rc, out, _ = _git(["log", "-1", "--format=%ct", f"refs/heads/orch/{ticket}", "--"], top, read_only=True)
    try:
        return (time.time() - int(out)) / 86400 if rc == 0 else None
    except ValueError:
        return None


def _sweep_branches(root: Path, top, deadline: float, notes: list[str]) -> None:
    """(3) orch/<ticket> branches left behind by removed copies: merged ones go at once (`-d`); an
    unmerged one
    only when its ticket is done/closed in the main store, no copy or live run exists, and BRANCH_DAYS
    passed
    since its last commit (the commit's own time) and since orch removed the copy (orch's note, which
    can only
    make it longer)."""
    if top is None:
        return
    rc, out, _ = _git(["for-each-ref", "--format=%(refname:short)", "refs/heads/orch/"], top, read_only=True)
    if rc != 0:
        return
    removed_at = {i["ticket"]: i["at"] for i in _pending(root)["branches"]}
    reg = registry(root)
    for name in out.splitlines():
        if _out_of_time(deadline):
            return
        tid = name.removeprefix("orch/")
        if not _TID.fullmatch(tid) or name != f"orch/{tid}":
            continue
        if tid in reg or not _ticket_closed(root, tid) or _alive_here(root, tid):
            continue
        want = _want(root, tid)
        if want is not None and os.path.lexists(want):
            continue
        if _delete_branch(top, tid):
            _mark(root, "branches", tid)
            continue
        age = _tip_age_days(top, tid)
        if age is None:
            continue
        if tid in removed_at:
            age = min(age, _age_days(removed_at[tid]))
        if age >= BRANCH_DAYS and _delete_branch(top, tid, force=True):
            _mark(root, "branches", tid)
            notes.append(f"{tid}: deleted its unmerged branch after {BRANCH_DAYS} days")


@contextlib.contextmanager
def _gone_locked(home: Path, d: Path):
    """Yields whether `d`'s workspace is still known to be gone, read AND held under the copies-state lock, so
    a workspace that comes back (_remember_copies) cannot claim the folder between the check and the move."""
    with runs.locked(home / ".copies-state", "_known_copies"):
        try:
            _counter, known = _copies_store(home, _copies_key(home))
        except (OSError, ValueError, Refused):
            yield False
            return
        yield _known_gone(d, known)


def orphaned(root: Path) -> list[dict]:
    """Copy folders of workspaces that are not there any more (project moved or deleted, or its id changed):
    [{ws8, copies}]. Only reported, never deleted by a sweep: a moved project looks the same."""
    try:
        base = _copies_base(addons.home(root))
    except Refused:
        return []
    mine = copies_dir(root)
    out: list[dict] = []
    try:
        entries = sorted(os.scandir(base), key=lambda e: e.name)
    except OSError:
        return out
    for ent in entries:
        d = base / ent.name
        if not _WS8.fullmatch(ent.name) or _is_link(d) or not d.is_dir() or d == mine:
            continue
        if not _known_gone(d):
            continue
        try:
            n = sum(1 for e in os.scandir(d) if _TID.fullmatch(e.name) and e.is_dir(follow_symlinks=False))
        except OSError:
            continue
        if n:
            out.append({"ws8": ent.name, "copies": n})
    return out


def _nothing_in_it(top: Path, want: Path, ticket: str) -> bool:
    """The copy holds nothing the project does not have: it is this project's copy on its own line of work,
    no file in it is changed, new or ignored, and every commit of that line is in the project's current
    commit. Anything git cannot say is False."""
    ref = f"refs/heads/orch/{ticket}"
    if _is_link(want) or not want.is_dir() or not _is_our_worktree(top, want):
        return False
    if not _git_has_worktree(top, want, f"orch/{ticket}"):
        return False
    rc, changed, _ = _git(
        ["status", "--porcelain", "--untracked-files=all", "--ignored"], want, read_only=True
    )
    if rc != 0 or changed:
        return False
    return _git(["merge-base", "--is-ancestor", ref, "HEAD"], top, read_only=True)[0] == 0


def leave(root: Path) -> dict:
    """`orch uninstall` (ORCH-2299, R8.5): take back the helpers' separate copies and their orch/<ticket>
    lines of work. A closed ticket's copy goes the usual way (remove: nothing lost). A copy that holds
    nothing (_nothing_in_it) goes with git's own safe commands (no force: git refuses when anything would be
    lost). Everything else stays and is listed with the command that removes it.
    {"removed": [names], "kept": [{"ticket", "path", "why", "command"}]}; never raises."""
    out: dict = {"removed": [], "kept": []}
    try:
        tids = list(registry(root))
    except Exception:  # noqa: BLE001
        tids = []
    if not tids:  # nothing of orch's in git either: touch nothing (no lock file in a folder already left)
        with contextlib.suppress(Exception), _scoped(root):
            top = _top_of(root)
            listed = ["for-each-ref", "--format=%(refname)", "refs/heads/orch/"]
            if top is None or not _git(listed, top, read_only=True, filters=False)[1].strip():
                return out
    for tid in tids:
        with contextlib.suppress(Exception):
            remove(root, tid)  # closed and brought back (or dropped): the regular way
    try:
        with _scoped(root), runs.locked(root, LOCK_ID, wait=LOCK_WAIT):
            top = _top_of(root)
            reg = registry(root)
            for tid in tids:
                want = _want(root, tid)
                name = _leave_name(root, tid)
                if tid not in reg:
                    if want is None or not os.path.lexists(want):
                        out["removed"].append(f"The separate copy of {name}")
                    continue
                paths = reg[tid].get("paths") or []
                where = str(want) if want is not None and not _is_multi(paths) else None
                if where is None and paths:
                    where = str(Path(paths[0]["path"]).parent)
                gone = False
                if top is not None and want is not None and not _is_multi(paths):
                    with contextlib.suppress(Exception):
                        if not os.path.lexists(want) or _nothing_in_it(top, want, tid):
                            if os.path.lexists(want):
                                _git(["worktree", "remove", "--", str(want)], top)
                            _git(["worktree", "prune"], top, filters=False)
                            gone = not os.path.lexists(want)
                            if gone:
                                _drop_entry(root, tid, [])
                                _git(["branch", "-d", "--", f"orch/{tid}"], top, filters=False)
                if gone:
                    out["removed"].append(f"The separate copy of {name} (nothing was in it)")
                    continue
                # one git project: git's own command; a copy of several projects has one per project, so
                # none is printed (the folder is named and the person decides)
                one = where and not _is_multi(paths)
                command = f'git worktree remove --force "{where}"' if one else ""
                out["kept"].append(
                    {
                        "ticket": tid,
                        "path": where,
                        "why": f"the separate copy of {name} holds work that is not in your project",
                        "command": command,
                    }
                )
            if top is not None:  # lines of work without a copy: gone when merged, else listed
                rc, refs, _ = _git(
                    ["for-each-ref", "--format=%(refname)", "refs/heads/orch/"],
                    top,
                    read_only=True,
                    filters=False,
                )
                copies = {k["ticket"] for k in out["kept"]}
                for name in refs.split() if rc == 0 else []:
                    branch = name.removeprefix("refs/heads/")
                    tid = branch.removeprefix("orch/")
                    if not _TID.fullmatch(tid):
                        continue
                    if tid not in copies:
                        _git(["branch", "-d", "--", branch], top, filters=False)
                    still = _git(
                        ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
                        top,
                        read_only=True,
                        filters=False,
                    )[0]
                    if still != 0:
                        continue
                    drop = f"git branch -D {branch}"
                    mine = next((k for k in out["kept"] if k["ticket"] == tid), None)
                    if mine is not None:
                        mine["command"] = (mine["command"] + " ; " if mine["command"] else "") + drop
                    else:
                        out["kept"].append(
                            {
                                "ticket": tid,
                                "path": None,
                                "why": f"the helper's work on {_leave_name(root, tid)} is saved in your "
                                f"project's git history as {branch} and is not in your project",
                                "command": drop,
                            }
                        )
    except Exception:  # noqa: BLE001 - leaving never fails on the copies; what is there stays
        pass
    with contextlib.suppress(Exception):
        # Copies taken back in the last day wait in the trash (files git ignores are only there). Nothing
        # empties it once orch is gone from this folder, so it is named like everything else that stays.
        d = copies_dir(root)
        trash = d / TRASH if d is not None else None
        waits = trash is not None and not _is_link(trash) and trash.is_dir()
        if waits and any(True for _ in os.scandir(trash)):
            out["kept"].append(
                {
                    "ticket": None,
                    "path": str(trash),
                    "why": "copies of finished tickets that orch took back in the last day wait in a folder "
                    "of their own",
                    "command": "",
                }
            )
    with contextlib.suppress(Exception):
        d = copies_dir(root)
        if d is not None and not out["kept"] and d.is_dir() and not _is_link(d):
            left = [e.name for e in os.scandir(d)]
            if all(n in (".owner", ".trash") for n in left) and not any((d / ".trash").glob("*")):
                (d / ".owner").unlink(missing_ok=True)
                with contextlib.suppress(OSError):
                    (d / ".trash").rmdir()
                d.rmdir()
                with contextlib.suppress(OSError):
                    d.parent.rmdir()  # only when no other workspace has copies there
    return out


def _leave_name(root: Path, tid: str) -> str:
    try:
        return tickets.load(root, tid).get("key") or tid
    except Exception:  # noqa: BLE001
        return tid


def remove_orphaned(root: Path, ws8: str, discard: bool = False) -> list[str]:
    """A PERSON's explicit decision (CLI, or the dashboard's Remove): take back the copies of a
    workspace that
    is not here. Each copy's changes are saved on its branch first when git can do it (the project's
    repository
    is still reachable); one that cannot be saved stays, unless `discard` (CLI only: "throw the changes
    away").
    Refused for an agent. Never touches a workspace that is there."""
    if tickets.agent_tool():
        raise Refused("Only a person can remove copies of a project that is gone.")
    if not isinstance(ws8, str) or not _WS8.fullmatch(ws8):
        raise Refused("That is not a copies folder.")
    base = _copies_base(addons.home(root))
    d = base / ws8
    notes: list[str] = []
    home = addons.home(root)
    still_here = "That project is still here (or is not a copies folder). Nothing was removed."
    if _is_link(d) or not d.is_dir() or d == copies_dir(root):
        raise Refused(still_here)
    with _gone_locked(home, d) as gone:
        if not gone:
            raise Refused(still_here)
    with _scoped(root):
        for name in sorted(e.name for e in os.scandir(d)):
            c = d / name
            if not _TID.fullmatch(name) or _is_link(c) or not c.is_dir():
                continue
            saved = False
            try:
                rc, common, _ = _git(
                    ["rev-parse", "--path-format=absolute", "--git-common-dir"],
                    c,
                    read_only=True,
                    filters=False,
                )
                top = Path(common).parent if rc == 0 and Path(common).name == ".git" else None
                if top is not None and _is_our_worktree(top, c):
                    saved, why = _save_leftovers(c, name)
                else:
                    why = "git cannot reach the project of this copy"
            except Exception as e:  # noqa: BLE001
                why = str(e)
            if saved or discard:
                with _gone_locked(home, d) as gone:
                    moved = _to_trash(c, name) if gone else False
                if moved is False:
                    notes.append(f"{name}: kept: the project is back. Nothing more was removed.")
                    break
                if moved is None:
                    notes.append(f"{name}: could not be moved away (a file is in use?)")
                else:
                    _log(root, f"{ws8}/{name}: removed by a person ({'saved' if saved else 'discarded'})")
            else:
                notes.append(f"{name}: kept: {why}")
        if _empty_trash_in(root, d, time.monotonic() + 300, grace=False) and not any(
            _TID.fullmatch(e.name) for e in os.scandir(d)
        ):
            with runs.locked(addons.home(root) / ".copies-state", "_known_copies"):
                key = _copies_key(addons.home(root))
                counter, known = _copies_store(addons.home(root), key)
                if ws8 not in known or not _known_gone(d, known):
                    raise Refused("The copies identity changed. Nothing more was removed.")
                try:
                    with contextlib.suppress(FileNotFoundError):
                        (d / TRASH).rmdir()
                    (d / ".owner").unlink()
                    try:
                        d.rmdir()
                    except OSError:
                        _write_copies_owner(d, known[ws8]["main"])
                        raise
                except OSError as e:
                    notes.append(f"{ws8}: kept: could not remove the copies folder: {e}")
                else:
                    known.pop(ws8)
                    try:
                        _save_copies_store(addons.home(root), key, counter, known)
                    except OSError as e:
                        notes.append(
                            f"{ws8}: copies folder removed, but could not update the identity store: {e}"
                        )
    return notes


def retry(root: Path, ticket: str) -> list[str]:
    """A PERSON's "Try again" for a copy kept because git was interrupted: remove the stale index.lock of THIS
    copy (exactly <the project's .git>/worktrees/<name>/index.lock, a plain file older than
    LOCK_STALE_SECONDS;
    safegit runs no such operation, so it is a plain unlink with these checks), then remove the copy through
    the normal path. Refused for an agent."""
    if tickets.agent_tool():
        raise Refused("Only a person can do this.")
    if not isinstance(ticket, str) or not _TID.fullmatch(ticket):
        raise Refused(f"'{ticket}' is not a ticket id.")
    with _scoped(root), start_lock(root):
        if _alive_here(root, ticket):
            raise Refused(f"{INTERRUPTED}: a helper is still working in the copy. Try again when it ends.")
        want = _want(root, ticket)
        ent = registry(root).get(ticket)
        if want is None or not ent or not any(_same(Path(e["path"]), want) for e in ent["paths"]):
            raise Refused("That copy is not in the list.")
        if _owned(root, want) and os.path.lexists(want) and not _is_link(want):
            lock = _stale_index_lock(want)
            top = _top_of(root)
            if lock is not None and top is not None:
                try:
                    common = top / ".git"
                    wt = lock.parent
                    expected = common / "worktrees" / wt.name
                    backlink = wt / "gitdir"
                    if (
                        not _is_link(wt)
                        and not _is_link(common / "worktrees")
                        and wt == expected
                        and lock.resolve() == expected.resolve() / "index.lock"
                        and not lock.is_symlink()
                        and not backlink.is_symlink()
                        and Path(backlink.read_text(encoding="utf-8").strip()).resolve()
                        == (want / ".git").resolve()
                    ):
                        lock.unlink()
                        _log(root, f"{ticket}: removed a stale index.lock at a person's request")
                except OSError as e:
                    raise Refused(f"The old lock file could not be removed: {e}") from None
        before = getattr(_ctx, "deadline", None)
        _ctx.deadline = time.monotonic() + SWEEP_BUDGET
        try:
            _bring_back_locked(root, ticket)
            _ctx.deadline = time.monotonic() + SWEEP_BUDGET  # the removal's own time, whatever the merge took
            notes = _remove_locked(root, ticket)
        finally:
            _ctx.deadline = before
    spawn_trash_clean(root)
    return notes


def sweep(root: Path, budget: float = SWEEP_BUDGET) -> list[str]:
    """Take back every copy nobody needs, within `budget` seconds. The notes say what stayed. NEVER
    raises and
    never waits for the lock more than SWEEP_WAIT: a busy lock means a copy is being made or removed right
    now, and the next sweep does it. Order: (1) done/closed/missing tickets, (2) orphan folders of closed
    tickets, (3) leftover branches. The trash is emptied by a detached process. Triggers: orch start,
    orch run
    start, orch copy clean, the dashboard's "Clean up now"."""
    notes: list[str] = []
    try:
        deadline = time.monotonic() + budget
        with _scoped(root):
            try:
                with runs.locked(root, LOCK_ID, wait=SWEEP_WAIT), _one_look():
                    before = getattr(_ctx, "deadline", None)
                    _ctx.deadline = deadline
                    try:
                        top = _top_of(root)
                        for step in (_sweep_legacy, _sweep_registry, _sweep_orphans, _sweep_branches):
                            step(root, top, deadline, notes)
                    finally:
                        _ctx.deadline = before
            except Refused:
                notes.append("busy: the next sweep does it")
        spawn_trash_clean(root)
    except Exception as e:  # noqa: BLE001 - a sweep never stops the person's command
        notes.append(f"the sweep stopped: {e}")
    for n in notes:
        _log(root, n)
    return notes


# ---------------------------------------------------------------- how much room copies take (dashboard)


def usage(root: Path, seconds: float = 3.0, max_entries: int = 200_000) -> dict:
    """{"copies": N, "bytes": X, "partial": bool, "orphaned": [{ws8, copies}]}: live registered copies
    and ticket-named folders' size (a capped walk, no links followed; `partial` when the cap stopped it),
    and the copies of projects that are gone. Never on a request path."""
    d = copies_dir(root)
    out = {"copies": count(root), "bytes": 0, "partial": False, "orphaned": [], "changed": 0, "stuck": []}
    with contextlib.suppress(Exception):
        out["orphaned"] = orphaned(root)
        doc = _pending(root)
        out["changed"] = sum(1 for i in doc["trash"] if i.get("changed"))
        out["stuck"] = [
            {"ticket": i["ticket"], "reason": i["reason"]} for i in doc["kept"] if i.get("stale_lock")
        ]
    if d is None or not d.is_dir() or _is_link(d):
        return out
    end = time.monotonic() + seconds
    seen = 0
    stack: list[str] = []
    try:
        for e in os.scandir(d):
            if _TID.fullmatch(e.name) and e.is_dir(follow_symlinks=False):
                stack.append(e.path)
    except OSError:
        return out
    while stack:
        cur = stack.pop()
        try:
            for e in os.scandir(cur):
                seen += 1
                if seen > max_entries or time.monotonic() > end:
                    out["partial"] = True
                    return out
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    out["bytes"] += e.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return out
