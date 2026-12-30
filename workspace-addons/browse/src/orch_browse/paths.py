"""Where the browser add-on keeps its files (all under .orch/addons/browse/, kept out of git).

sites/<ticket>.json   the ticket's own site list (changed only by a person)
sites/_workspace.json the workspace's permanent site list: it holds for every ticket (O-21, owner 28 Nov)
                      both: "all": true while a person has "All sites" on (ORCH-6376); the list is kept and rests.
                      An older version does not know the key, so there the list counts
sites/asked/<ticket>.json  which of the ticket's cards about sites were acted on (ask.py)
run/<ticket>/         the broker's 0700 folder: channel, state, network log, path of the temp profile
shots/<ticket>/       pictures taken with orch browse shot
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from . import netcheck

SOCK_MAX = 100  # macOS allows 104 bytes for a socket path (bytes, not characters: an umlaut takes two)


def base(root: Path) -> Path:
    return root / ".orch" / "addons" / "browse"


def _private(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def run_dir(root: Path, tid: str) -> Path:
    return _private(base(root) / "run" / tid)


def shots_dir(root: Path, tid: str) -> Path:
    return _private(base(root) / "shots" / tid)


def socket_path(run: Path) -> Path:
    p = run / "b.sock"
    if len(os.fsencode(p)) <= SOCK_MAX:
        return p
    short = Path(tempfile.gettempdir()) / f"orch-browse-{os.getuid() if hasattr(os, 'getuid') else 0}"
    _private(short)
    return short / (hashlib.sha256(str(run).encode()).hexdigest()[:16] + ".sock")


def sites_file(root: Path, tid: str) -> Path:
    return base(root) / "sites" / f"{tid}.json"


WORKSPACE_LIST = "_workspace"  # never a ticket id (those start with t_)
# The run that holds the browser a person opened on the dashboard's Browser page (O-20). Not a ticket id (those have
# 6 to 16 characters after t_), and no `orch browse` command takes it: only the dashboard, for a signed-in person.
OWN_RUN = "t_self"
MAX_SITES = 5000  # one list; far above what a person keeps, and the filter reads it on every connection


def workspace_sites_file(root: Path) -> Path:
    return base(root) / "sites" / f"{WORKSPACE_LIST}.json"


# file -> ((mtime_ns, size, file number), (its sites, is "All sites" on, when that last changed)): see _read
_READ: dict[str, tuple[tuple[int, int, int], tuple[list[str], bool, str]]] = {}


def _read(f: Path) -> tuple[list[str], bool, str]:
    """One stored list, its "All sites" switch and when that last changed. Missing = empty; damaged = an error (the filter then allows nothing). The network filter
    asks on every connection, so a file that did not change is not read and checked again (1,000 sites took
    4 ms each time); a damaged file is never kept."""
    try:
        st = f.stat()
    except OSError:
        return [], False, ""
    # a saved list is a new file (os.replace), so its file number changes even where times are coarse
    mark, hit = (st.st_mtime_ns, st.st_size, st.st_ino), _READ.get(str(f))
    if hit and hit[0] == mark:
        sites, every, at = hit[1]
        return list(sites), every, at
    doc = json.loads(f.read_text(encoding="utf-8"))
    sites = doc.get("sites", []) if isinstance(doc, dict) else None
    if not isinstance(sites, list) or not all(isinstance(s, str) for s in sites):
        raise ValueError('the file must hold {"sites": ["example.com", ...]}')
    every, at = doc.get("all", False), doc.get("all_at", "")
    if not isinstance(every, bool) or not isinstance(at, str):  # never "on" by an odd value
        raise ValueError('"all" must be true or false')  # noqa: TRY004 - a damaged list, as above
    out = [netcheck.norm_site(s) for s in sites]
    if len(_READ) > 256:
        _READ.clear()
    _READ[str(f)] = (mark, (out, every, at))
    return list(out), every, at


_FILE_BUSY = os.name == "nt"
FILE_BUSY_SECONDS = 5.0


def _replace(src, dst) -> None:
    """os.replace; Windows refuses it while a reader holds the target open (the filter reads the site list on
    every connection, every status call reads state.json): try again briefly. Like orch.procs.replace, kept
    here because the broker also runs in a Python without the core."""
    end = time.monotonic() + FILE_BUSY_SECONDS
    while True:
        try:
            return os.replace(src, dst)
        except PermissionError:
            if not _FILE_BUSY or time.monotonic() > end:
                raise
            time.sleep(0.005)


def _replace_text(f: Path, text: str) -> None:
    """Write a whole file in one step through a temp file of its own: two writers at once never share one temp
    file (ORCH-3854: a fixed `.tmp` let one writer move the other's half-written file into place)."""
    fd, tmp = tempfile.mkstemp(prefix="." + f.name + ".", suffix=".tmp", dir=str(f.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        _replace(tmp, f)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@contextlib.contextmanager
def sites_lock(root: Path, timeout: float = 15.0):
    """One change of the site lists at a time across processes (the dashboard and the orch browse command): hold
    it from reading a list to saving it, so two changes at once both stay (ORCH-3854)."""
    folder = _private(base(root) / "sites")
    with open(folder / ".lock", "a+b") as f:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _lock(f)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        "Another change to the site list is still being saved. Try again."
                    ) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)


if os.name == "nt":  # pragma: no cover - CI runs Windows separately
    import msvcrt

    def _lock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _write_sites(f: Path, sites: list[str], every: bool | None = None) -> None:
    """every: None keeps the switch as it is; a damaged file had none on."""
    if len(set(sites)) > MAX_SITES:
        raise ValueError(f"a site list holds at most {MAX_SITES} sites")
    try:
        _old, was, at = _read(f)
    except (ValueError, OSError):
        was, at = False, ""
    if every is not None and every != was:
        was, at = every, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    doc: dict = {"sites": sorted(set(sites))}
    if was:
        doc["all"] = True
    if at:
        doc["all_at"] = at
    _private(f.parent)
    _replace_text(f, json.dumps(doc, indent=1) + "\n")


def load_ticket_sites(root: Path, tid: str) -> list[str]:
    """The ticket's own extra sites (without the workspace's list)."""
    return _read(sites_file(root, tid))[0]


def load_workspace_sites(root: Path) -> list[str]:
    """The workspace's permanent list: these sites may open for every ticket."""
    return _read(workspace_sites_file(root))[0]


def own_switch(root: Path, tid: str | None) -> tuple[bool, str]:
    """("All sites" is on in this one list, when that last changed); tid None: the workspace's."""
    _sites, every, at = _read(sites_file(root, tid) if tid else workspace_sites_file(root))
    return every, at


def all_sites(root: Path, tid: str | None = None) -> str | None:
    """Where "All sites" is on for this ticket: "workspace" (for every ticket), "ticket", or None. A damaged list
    is an error, as in load_sites."""
    if own_switch(root, None)[0]:
        return "workspace"
    return "ticket" if tid and own_switch(root, tid)[0] else None


def rule(root: Path, tid: str) -> tuple[list[str], bool]:
    """What the network filter asks on every connection: the sites this ticket may open, and whether every site
    may. Both lists are read whatever the switch says: a damaged one allows nothing."""
    sites = load_sites(root, tid)
    return sites, all_sites(root, tid) is not None


def load_sites(root: Path, tid: str) -> list[str]:
    """The sites this ticket's browser may open: the workspace's permanent list and the ticket's own, each
    once, whether or not "All sites" is on. A damaged list is an error (the filter then allows nothing)."""
    return sorted(set(load_workspace_sites(root)) | set(load_ticket_sites(root, tid)))


def sites_by_source(root: Path, tid: str | None = None) -> list[dict]:
    """The allowed sites with where each comes from: [{"site", "source": "workspace" | "ticket"}], by name.
    A site on both lists is the workspace's (it holds for every ticket anyway)."""
    ws = set(load_workspace_sites(root))
    own = set(load_ticket_sites(root, tid)) - ws if tid else set()
    return [{"site": s, "source": "workspace" if s in ws else "ticket"} for s in sorted(ws | own)]


def save_sites(root: Path, tid: str, sites: list[str], every: bool | None = None) -> None:
    """Write the ticket's own list. every: turn its "All sites" on or off; None leaves it."""
    _write_sites(sites_file(root, tid), sites, every)


def save_workspace_sites(root: Path, sites: list[str], every: bool | None = None) -> None:
    _write_sites(workspace_sites_file(root), sites, every)


def write_state(run: Path, doc: dict) -> None:
    _replace_text(run / "state.json", json.dumps(doc))


def read_state(run: Path) -> dict:
    try:
        return json.loads((run / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _try_lock(fd: int) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextlib.contextmanager
def start_lock(run: Path, wait: float = 100.0, sleep=time.sleep, clock=time.monotonic):
    """Only one broker start per ticket at a time: two `open` at once would start two brokers that delete each
    other's profile and socket. Yields True once held, False when another start still holds it after `wait`
    seconds (longer than one start may take). The operating system frees it when the holder dies."""
    fd = os.open(run / "start.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = clock() + wait
        got = _try_lock(fd)
        while not got and clock() < deadline:
            sleep(0.2)
            got = _try_lock(fd)
        try:
            yield got
        finally:
            if got and sys.platform == "win32":
                import msvcrt

                with contextlib.suppress(OSError):
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)  # closing frees the POSIX lock


def broker_lock(run: Path) -> int | None:
    """The running broker's lock, held from before it touches the profile or socket until it exits (the operating
    system frees it then, also when it is killed). None: another broker of this ticket runs or is starting."""
    fd = os.open(run / "broker.lock", os.O_RDWR | os.O_CREAT, 0o600)
    if _try_lock(fd):
        return fd
    os.close(fd)
    return None


def clean_leftovers(run: Path) -> None:
    """A broker that was killed left its temp profile behind: delete it at the next start."""
    f = run / "profile.path"
    try:
        old = Path(f.read_text(encoding="utf-8").strip())
    except OSError:
        return
    if old.name.startswith("orch-browse-") and old.parent == Path(tempfile.gettempdir()):
        shutil.rmtree(old, ignore_errors=True)
    f.unlink(missing_ok=True)


def forget_run(run: Path) -> None:
    """Drop what points at an ended broker. profile.path stays while its temp folder is still there (Windows: the
    browser was still running and held it), so the next start deletes it (clean_leftovers)."""
    f = run / "profile.path"
    try:
        left = Path(f.read_text(encoding="utf-8").strip()).is_dir()
    except OSError:
        left = False
    for name in ("channel.json",) if left else ("profile.path", "channel.json"):
        (run / name).unlink(missing_ok=True)
    s = socket_path(run)
    try:
        s.unlink()
    except OSError:
        pass
