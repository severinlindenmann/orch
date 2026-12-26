"""Usage is kept once per computer user (ORCH-943): the helper tools' logins belong to the computer user, not to a
workspace, so two workspaces that each switched by their own rules swapped the account back and forth.

Folder: `<orch tool home>/usage/` (the same home as running.json; ORCH_HOME in tests). It holds what Usage kept per
workspace before (accounts.json, history.jsonl, settings.json, switching.json, share.json, starts.json) plus:

- `workspaces.json` {"<workspace path>": {"name", "seen", "new"?}}: every workspace whose Usage looked lately;
  `new` = its first look came after the route setting existed (used_before, ORCH-4910).
- `switcher.json` {"workspace", "name", "since", "by"}: the one workspace whose Usage loop looks and switches.
  Its loop holds an OS lock on `switcher.lock` while it runs; a lock nobody holds means that loop is gone, so a
  dead owner frees it at once (no pid or clock guess). A person moves it with take_over(); a helper never does.
- `switch.lock`: held around one switch, with the owner checked again inside it, so a take-over can never land
  in the middle of a switch.
- `switched.jsonl`: one line per switch {"n", "at", "workspace", "name", "from", "to"}, numbered; tend in every
  workspace (with or without Usage) carries its helpers on when it sees a number it did not act on yet.

A workspace's old `.orch/addons/usage/` files are taken over once (import_local); they stay where they were, with
`moved.json` next to them saying where they went. Without orch (the add-on alone) the workspace folder is used.
Only labels, numbers and times: never a login, token, key or address.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

# The words people see (owner's pick on ORCH-943, card q2). {name} = the workspace that switches.
WORDS = {
    "title": "{name} switches the accounts on this computer",
    "text": "This workspace follows: same accounts, stops and order, and its helpers go on after each switch.",
    "follow": "Follow",
    "take": "Take over",
    "tag": "Switched by {name}",
    "switched": "Account switched by {name}",
}
SHARED_FILES = (
    "accounts.json",
    "history.jsonl",
    "settings.json",
    "switching.json",
    "share.json",
    "starts.json",
)
MOVED = "moved.json"
HISTORY_LOCK = ".history.lock"  # history.jsonl: appends and the take-over rewrite
TAKE_OVER_GRACE_SECONDS = 120  # after a take-over, only the new owner may pick up the free lock this long
SEEN_DAYS = 14  # a workspace whose Usage did not look for this long is left out of the list


def local_dir(root: Path) -> Path:
    """The workspace's own Usage folder (before ORCH-943 everything was here)."""
    return root / ".orch" / "addons" / "usage"


def shared_dir(root: Path | None = None) -> Path | None:
    """`<tool home>/usage`, or None when orch cannot say where its home is (the add-on alone, or a refused home)."""
    if os.environ.get("ORCH_USAGE_LOCAL") == "1":  # tests of the old single-workspace layout
        return None
    try:
        from orch import addons
    except Exception:  # noqa: BLE001 - no orch core: the add-on keeps its files in the workspace
        return None
    try:
        return addons.home(root) / "usage"
    except Exception:  # noqa: BLE001 - a refused home (strict tests without ORCH_HOME): the workspace folder
        return None


def label(root: Path) -> str:
    """The workspace's name as people see it: [workspace] name, else the folder name."""
    try:
        from orch import config

        n = config.workspace_name(root)
    except Exception:  # noqa: BLE001
        n = None
    return n or Path(root).resolve().name


def key(root: Path) -> str:
    return str(Path(root).resolve())


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(p: Path) -> dict:
    """{} when missing or unreadable (the core's shared state-file helper: utf-8, a byte order mark skipped)."""
    from orch import statefile  # the core, imported when used (Usage starts fast)

    return statefile.read_json(p)


def _write(p: Path, data: dict) -> None:
    """New file + rename; on Windows a reader holding the file open is waited out (shared helper)."""
    from orch import statefile  # the core, imported when used (Usage starts fast)

    statefile.write_json(p, data, indent=1)


# ---------------------------------------------------------------- OS locks


def _try_lock(f) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(f) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    f.close()  # POSIX: closing the file lets go of the flock


def _open_lock(p: Path):
    p.parent.mkdir(parents=True, exist_ok=True)
    return open(p, "a+b")


@contextmanager
def held(
    p: Path, wait: float = 10.0, busy: str = "Usage is busy saving another change. Try again in a moment."
):
    """Hold the OS lock on p for the block. A crashed holder lets go by itself (the OS drops its locks)."""
    from .store import Refused

    f = _open_lock(p)
    deadline = time.monotonic() + wait
    while not _try_lock(f):
        if time.monotonic() > deadline:
            f.close()
            raise Refused(busy)
        time.sleep(0.05)
    try:
        yield
    finally:
        _unlock(f)


HISTORY_MAX_BYTES = (
    2 * 1024 * 1024
)  # a history past this moves to <name>.1.jsonl (one older file kept, ORCH-3870)


def older(p: Path) -> Path:
    """The one older history file a rotation keeps: history.jsonl -> history.1.jsonl."""
    return p.with_name(f"{p.stem}.1{p.suffix}")


def append_lines(p: Path, rows: list[dict]) -> None:
    """Add lines to a history file under its own lock, so a rewrite of the file (taking over a workspace's old
    history) never loses a line written meanwhile. Its own lock, never the Usage lock: callers may hold that one.
    Past HISTORY_MAX_BYTES the file moves to older(p) (the one before that goes) and a new one starts."""
    p.parent.mkdir(parents=True, exist_ok=True)
    with held(p.parent / HISTORY_LOCK):
        with open(p, "a", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        try:
            if p.stat().st_size > HISTORY_MAX_BYTES:
                os.replace(p, older(p))
        except OSError:
            pass  # Windows: a reader holds it open; the next line tries again


def _replace(p: Path, body: str, prefix: str) -> None:
    """Write a whole file at once; a write that fails leaves no temporary file behind. Windows: a reader holding
    the file open is waited out (orch.procs.replace), as for the other state files here."""
    from orch import procs  # the core, imported when used (Usage starts fast)

    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        procs.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- taking over a workspace's old files


def _merge_history(old: Path, new: Path, name: str) -> None:
    with held(new.parent / HISTORY_LOCK):  # no line written meanwhile is lost by the rewrite
        rows = []
        for p, mark in ((new, None), (old, name)):
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    if mark and not r.get("workspace"):
                        r["workspace"] = mark
                    rows.append(r)
        rows.sort(key=lambda r: str(r.get("at") or ""))  # stable: same second keeps file order
        _replace(new, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), ".history.")


def _merge_accounts(old: dict, new: dict, name: str) -> tuple[dict, list[str]]:
    """Accounts already kept for the computer win; accounts only this workspace had are added at the end. The
    same for a limit over all accounts of a provider (`together`): the computer's own wins, one only this
    workspace had comes along. Returns (accounts file, plain notes of what was not taken)."""
    accounts = [a for a in new.get("accounts") or [] if isinstance(a, dict)]
    notes = []
    by_source = {
        (a.get("source") or {}).get("key") or a.get("label"): a for a in accounts if isinstance(a, dict)
    }
    ids = {a.get("id") for a in accounts if isinstance(a, dict)}
    from .store import _check_account, _check_together

    for a in old.get("accounts") or []:
        if not isinstance(a, dict) or not _check_account(a):
            continue  # a row Usage would not read itself is not taken over
        k = (a.get("source") or {}).get("key") or a.get("label")
        mine = by_source.get(k)
        if mine is not None:
            if json.dumps(mine.get("rule"), sort_keys=True) != json.dumps(a.get("rule"), sort_keys=True):
                notes.append(f"{a.get('label')}: kept the rule already set for this computer, not {name}'s")
            continue
        a = dict(a)
        if a.get("id") in ids:
            from .store import new_id

            a["id"] = new_id(accounts)
        a["order"] = len(accounts) + 1
        accounts.append(a)
        ids.add(a["id"])
    out = {**new, "accounts": accounts}
    mine = new.get("together") if isinstance(new.get("together"), list) else []
    theirs = old.get("together") if isinstance(old.get("together"), list) else []
    have = {t.get("provider") for t in mine if isinstance(t, dict)}
    more = []
    for t in theirs:
        if not _check_together(t):
            continue  # a row Usage would not read itself is not taken over
        if t["provider"] in have:
            if next(m for m in mine if isinstance(m, dict) and m.get("provider") == t["provider"]) != t:
                notes.append(
                    f"{t['provider']} accounts together: kept the limit already set for this computer, not {name}'s"
                )
            continue
        have.add(t["provider"])
        more.append(t)
    if more:
        out["together"] = [*mine, *more]
    return out, notes


def import_local(root: Path, shared: Path) -> bool:
    """Take this workspace's old Usage files into the computer's folder once (the caller holds the store lock).
    The old files stay as they were (a backup), `moved.json` marks them as taken. True when something moved."""
    loc = local_dir(root)
    if not loc.is_dir() or (loc / MOVED).exists() or loc.resolve() == shared.resolve():
        return False
    present = [n for n in SHARED_FILES if (loc / n).is_file() and not (loc / n).is_symlink()]
    if not present:
        return False
    shared.mkdir(parents=True, exist_ok=True)
    name = label(root)
    notes: list[str] = []
    for n in present:
        src, dst = loc / n, shared / n
        if n == "history.jsonl":
            _merge_history(src, dst, name)
        elif not dst.exists() and n == "accounts.json":
            from .store import SCHEMA

            merged, notes = _merge_accounts(_read(src), {"schema": SCHEMA, "accounts": []}, name)
            _write(dst, merged)
        elif not dst.exists():
            shutil.copyfile(src, dst)
        elif n == "accounts.json":
            merged, notes = _merge_accounts(_read(src), _read(dst), name)
            _write(dst, merged)
        elif n == "starts.json":
            a, b = _read(src), _read(dst)
            a, b = ({**x, "starts": x["starts"] if isinstance(x.get("starts"), dict) else {}} for x in (a, b))
            starts = {**a["starts"], **b["starts"]}
            if starts:
                _write(dst, {**b, "starts": starts})
        elif n == "settings.json":
            a, b = _read(src), _read(dst)
            new = {k: a[k] for k in ("switching", "pace_order") if k in a and k not in b}
            if new:
                _write(dst, {**b, **new})
        # share.json and switching.json: the computer's own stay (one share, one loop memory)
    line = {
        "at": now(),
        "who": "usage",
        "what": f"took over {name}'s Usage settings for this computer",
        "account": None,
        "label": "Usage",
        "before": None,
        "after": "; ".join(notes) or None,
        "workspace": name,
    }
    append_lines(shared / "history.jsonl", [line])
    _write(loc / MOVED, {"to": str(shared), "at": now(), "files": present})
    return True


# ---------------------------------------------------------------- workspaces that use Usage here


def note_workspace(root: Path, shared: Path) -> None:
    """This workspace's Usage looked now (for the split per workspace and the carry-on list)."""
    p = shared / "workspaces.json"
    with held(shared / ".workspaces.lock"):
        d = _read(p)
        k = key(root)
        prev = d.get(k) if isinstance(d.get(k), dict) else {}
        stamp = now()
        if prev.get("seen", "")[:15] == stamp[:15] and prev.get("name") == label(root):
            return  # once per ten minutes is enough
        d[k] = {"name": label(root), "seen": stamp}
        if not prev or prev.get("new") is True:
            d[k]["new"] = True  # kept on every later look, so used_before never takes it for an old one
        _write(p, d)


def used_before(root: Path) -> bool:
    """This workspace used Usage before `[usage] route` existed (ORCH-4396): it has its own files from before
    ORCH-943, or a line in workspaces.json without `new`. The computer's accounts and settings say nothing about
    one workspace: every first list or look writes them, and other workspaces share them (ORCH-4910)."""
    loc = local_dir(root)
    if any((loc / n).exists() for n in (MOVED, "accounts.json", "settings.json", "switching.json")):
        return True
    shared = shared_dir(root)
    row = _read(shared / "workspaces.json").get(key(root)) if shared is not None else None
    return isinstance(row, dict) and row.get("new") is not True


def workspaces(shared: Path, at: datetime | None = None) -> dict[str, dict]:
    at = at or datetime.now(UTC)
    out = {}
    for k, v in _read(shared / "workspaces.json").items():
        try:
            if isinstance(v, dict) and at - _when(v["seen"]) < timedelta(days=SEEN_DAYS):
                out[k] = v
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


# ---------------------------------------------------------------- the one switcher (lease)


class Switcher:
    """The lease of one Usage loop. hold() once per look: True while this workspace is the switcher."""

    def __init__(self, root: Path, shared: Path):
        self.root, self.shared = Path(root), shared
        self._f = None

    @property
    def mine(self) -> bool:
        return self._f is not None

    def owner(self) -> dict:
        return _read(self.shared / "switcher.json")

    def hold(self) -> bool:
        me = key(self.root)
        cur = self.owner()
        if self._f is not None:
            if cur.get("workspace") == me:
                return True
            self.release()  # a person moved switching to another workspace: let go at once
            return False
        f = _open_lock(self.shared / "switcher.lock")
        if not _try_lock(f):
            f.close()
            return False  # another workspace's loop holds it
        # the lock was free: its last holder is gone (or let go after a take-over). Decide and write under the
        # switch lock, so a person's take-over at the same moment is never overwritten.
        try:
            with held(self.shared / "switch.lock", wait=5):
                cur = self.owner()
                if cur.get("workspace") not in (None, me) and just_taken(cur, self.shared):
                    _unlock(f)
                    return False  # a person just gave it to that workspace: it picks the lock up itself
                self._f = f
                if cur.get("workspace") != me:
                    prev = cur.get("name")
                    _write(
                        self.shared / "switcher.json",
                        {"workspace": me, "name": label(self.root), "since": now()},
                    )
                    on = _switching_on(self.root)
                    _history(
                        self.shared,
                        self.root,
                        lease_words(label(self.root), on)
                        + (f" ({prev} stopped)" if prev and not cur.get("taken") else ""),
                        switching=on,
                    )
        except Exception:
            if self._f is None:
                _unlock(f)
            raise
        return True

    def release(self) -> None:
        if self._f is not None:
            _unlock(self._f)
            self._f = None


def just_taken(cur: dict, shared: Path) -> bool:
    """A person moved switching to cur["workspace"] within the grace time, and that workspace's Usage is known."""
    if not cur.get("taken"):
        return False
    try:
        fresh = datetime.now(UTC) - _when(cur["since"]) < timedelta(seconds=TAKE_OVER_GRACE_SECONDS)
    except (KeyError, TypeError, ValueError):
        return False
    return fresh and cur.get("workspace") in workspaces(shared)


def owner(shared: Path) -> dict:
    """{"workspace", "name", "since", "running": bool}: who switches; running = its loop holds the lock now."""
    cur = _read(shared / "switcher.json")
    if not cur:
        return {}
    f = _open_lock(shared / "switcher.lock")
    free = _try_lock(f)
    _unlock(f) if free else f.close()
    return {**cur, "running": not free}


def take_over(root: Path, shared: Path, who: str) -> bool:
    """A person moves switching to this workspace. Waits for a switch in progress; the old owner's loop lets go on
    its next look. True when it changed. Refused for a helper (agent:...)."""
    from .store import Refused

    if not who.startswith("human:"):
        raise Refused("Only a person can move account switching to another workspace.")
    me = key(root)
    with held(shared / "switch.lock", wait=90, busy="A switch is running. Try again in a minute."):
        cur = _read(shared / "switcher.json")
        if cur.get("workspace") == me:
            return False
        _write(
            shared / "switcher.json",
            {"workspace": me, "name": label(root), "since": now(), "taken": True, "by": who},
        )
        _history(
            shared, root, f"{label(root)} took over switching from {cur.get('name') or 'no workspace'}", who
        )
    return True


def _switching_on(root: Path) -> bool:
    """Switch by itself (switching.switching_on, read here without importing switching)."""
    from . import route, switching

    try:
        return switching.switching_on(root) and not route.in_use(root)  # ORCH-4911: then nothing is switched
    except Exception:  # noqa: BLE001 - the history line is words only
        return False


def lease_words(name: str, on: bool) -> str:
    """The history line when a workspace's loop takes the lease (ORCH-3740): it only switches while switching is on."""
    return f"{name} switches the accounts now" if on else f"{name} watches the accounts now"


def _history(shared: Path, root: Path, what: str, who: str = "usage", switching: bool | None = None) -> None:
    line = {
        "at": now(),
        "who": who,
        "what": what,
        "account": None,
        "label": "Usage",
        "before": None,
        "after": None,
        "workspace": label(root),
    }
    if switching is not None:  # ORCH-3740: a lease line says whether switching was on when it was written
        line["switching"] = switching
    shared.mkdir(parents=True, exist_ok=True)
    append_lines(shared / "history.jsonl", [line])


def words(name: str) -> dict:
    return {k: v.replace("{name}", name) for k, v in WORDS.items()}


def followed(root: Path) -> str | None:
    """The switcher workspace this workspace said Follow to (its notice stays small), else None."""
    v = _read(local_dir(root) / "follow.json").get("workspace")
    return v if isinstance(v, str) else None


def follow(root: Path, shared: Path, who: str) -> bool:
    """Follow: keep switching where it is and show only the small line. True when it changed."""
    o = owner(shared)
    if not o.get("workspace") or o["workspace"] == key(root):
        from .store import Refused

        raise Refused("This workspace switches the accounts itself; there is nothing to follow.")
    if followed(root) == o["workspace"]:
        return False
    _write(local_dir(root) / "follow.json", {"workspace": o["workspace"], "at": now(), "by": who})
    return True


def view(root: Path, shared: Path | None) -> dict | None:
    """What the page and `orch usage status` say about the switcher; None without a computer folder."""
    if shared is None:
        return None
    o = owner(shared)
    if not o.get("workspace"):
        return {"mine": False, "running": False, "name": None, "followed": False}
    mine = o["workspace"] == key(root)
    out = {
        "mine": mine,
        "running": bool(o.get("running")),
        "name": o.get("name"),
        "since": o.get("since"),
        "followed": followed(root) == o["workspace"],
        "workspaces": sorted(v.get("name") or k for k, v in workspaces(shared).items()),
    }
    if not mine:
        out["words"] = words(o.get("name") or "another workspace")
    return out


def work_moves(root: Path, seen: dict | None = None) -> bool:
    """Work goes to another account by itself: this workspace switches, or the one that switches for the computer
    is running. `seen`: view()'s answer when the caller has it."""
    from . import switching

    o = seen or view(root, shared_dir(root))
    return switching.switching_on(root) or bool(o and not o.get("mine") and o.get("running"))


# ---------------------------------------------------------------- switch events (for the carry-on)


def note_switch(shared: Path, root: Path, before: str | None, after: str) -> int:
    """One numbered line per switch (the caller holds switch.lock). Returns its number."""
    p = shared / "switched.jsonl"
    last = last_switch(shared)
    n = (last.get("n") or 0) + 1 if last else 1
    row = {"n": n, "at": now(), "workspace": key(root), "name": label(root), "from": before, "to": after}
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return n


def last_switch(shared: Path) -> dict:
    try:
        with open(shared / "switched.jsonl", "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4096))
            tail = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    for line in reversed(tail):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get("n"), int):
            return r
    return {}
