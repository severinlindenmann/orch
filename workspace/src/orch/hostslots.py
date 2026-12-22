"""Host slots: one budget for heavy work on a computer that several helpers share (ORCH-4007).

Several helpers on one Mac started full test runs at the same moment (load 309 on 12 cores, 11 Dec). A host
slot is a counted lock that every heavy run takes first: `tests` (a pytest run, a ci_light set, `cargo test`
through `run tests`) and `browser` (a headless browser click-through). Default: 1 test slot (the owner's "two
helpers never run full test suites at once") and 2 browser slots; `limits.json` in the slot folder changes
them (`python -m orch.hostslots set tests 2`).

- A test slot is a budget of `workers` places (default half the cores) that runs share (ORCH-4864): a pytest
  run with one process takes 1, `-n N` takes N, a ci_light set its workers, `run tests` and `hold tests` a
  whole slot. A run waits until all its places are free. A holder whose record names no number (an older
  orch) counts as a whole slot.

- A slot is an `flock` on `<folder>/<kind>.<i>.lock`; the lock ends with the process that holds it (no time
  limit, no stale lease). The holder writes one line (pid, tag, since) into its file; `status` trusts a line
  only while the lock is really held.
- The folder is `/Users/Shared/orch-locks/slots` when it can be written (shared with the Mac CI runner's
  user, group orch-locks), else `/tmp/orch-slots-<uid>`: never HOME or ORCH_HOME, so test isolation (env -i,
  a temp HOME) still meets the same slots. Windows: no slots (a no-op).
- A process below a slot holder (ci_light's own pytest runs, a test that starts pytest) uses its ancestor's
  slot and never waits for it (no deadlock, whatever the environment says).
- Waiting is fair: each waiter keeps a locked `<kind>.wait.<pid>` file; only the oldest live waiter takes a
  slot.
- The Mac CI runner holds `/Users/Shared/orch-locks/heavy` (scripts/mac-runner/lock.sh) for each job: with 2
  or more test slots it counts as one busy slot; the job itself never waits (the merge queue is the
  bottleneck).
- `ORCH_HOST_SLOTS=off` turns every slot off (one run, e.g. a person's own).

    python -m orch.hostslots status              who holds what
    python -m orch.hostslots set <kind|workers> <n>
    python -m orch.hostslots run <kind> <tag> -- <cmd...>
    python -m orch.hostslots hold <kind> <tag>   prints "held" once it holds, keeps it until stdin closes
"""

from __future__ import annotations

import contextlib
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

ENV_SHARED = "ORCH_HOST_SLOTS_SHARED"  # tests only: a stand-in for the shared folder (no real CI runner lock)
SHARED = Path(os.environ.get(ENV_SHARED) or "/Users/Shared/orch-locks")
CI_LOCK = "heavy"  # scripts/mac-runner/lock.sh: the runner's current job
CI_LOCK_TTL_S = 150 * 60  # lock.sh's ORCH_LOCK_TTL_MIN default
KINDS = ("tests", "browser")
DEFAULTS = {"tests": 1, "browser": 2}
POLL_S = 2.0
MAX_WAIT_S = 2 * 3600.0  # then the run goes on without a slot (a holder that hangs never stops everyone)
SAY_EVERY_S = 60.0
ENV_DIR = "ORCH_HOST_SLOTS_DIR"  # tests only: a folder of their own
ENV_OFF = "ORCH_HOST_SLOTS"

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]


def off() -> bool:
    return fcntl is None or os.environ.get(ENV_OFF, "").strip().lower() in ("off", "0", "no", "false")


def folder() -> Path:
    if os.environ.get(ENV_DIR):
        d = Path(os.environ[ENV_DIR])
        d.mkdir(parents=True, exist_ok=True)
        return d
    if SHARED.is_dir() and os.access(SHARED, os.W_OK):
        d = SHARED / "slots"
        try:
            try:
                d.mkdir()
                os.chmod(d, 0o2770, follow_symlinks=False)  # setgid: the CI runner's user too
            except FileExistsError:
                pass
            st = os.lstat(d)
            if stat.S_ISDIR(st.st_mode) and os.access(d, os.W_OK):  # never a planted link
                return d
        except OSError:
            pass
    d = Path("/tmp") / f"orch-slots-{os.getuid()}"
    d.mkdir(mode=0o700, exist_ok=True)
    st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():  # a planted link or someone else's folder
        raise PermissionError(f"{d} is not this user's own folder")
    return d


def cores() -> int:
    return os.cpu_count() or 1


def limits(d: Path | None = None) -> dict:
    d = d or folder()
    out = {**DEFAULTS, "workers": max(2, cores() // 2)}
    try:
        got = json.loads((d / "limits.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = {}
    for k in (*KINDS, "workers"):
        v = got.get(k) if isinstance(got, dict) else None
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 64:
            out[k] = v
    return out


def set_limit(key: str, n: int, d: Path | None = None) -> dict:
    if key not in (*KINDS, "workers") or not 1 <= n <= 64:
        raise ValueError(f"set {', '.join(KINDS)} or workers to a number from 1 to 64")
    d = d or folder()
    cur = {k: v for k, v in limits(d).items()}
    cur[key] = n
    tmp = d / f".limits.{os.getpid()}.{time.time_ns()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o664)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(cur, sort_keys=True) + "\n")
    os.replace(tmp, d / "limits.json")
    return cur


# ---------------------------------------------------------------- the process table (ancestors, liveness)


def _table() -> dict[int, int]:
    """{pid: ppid} of every process (ps; empty when it can not be read)."""
    try:
        out = subprocess.run(["ps", "-Ao", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    t = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            t[int(parts[0])] = int(parts[1])
    return t


def ancestors(pid: int | None = None, table: dict[int, int] | None = None) -> set[int]:
    """This process and every parent above it (pid 1 excluded)."""
    pid = os.getpid() if pid is None else pid
    table = _table() if table is None else table
    out: set[int] = set()
    while pid > 1 and pid not in out:
        out.add(pid)
        pid = table.get(pid, 0)
    return out


def _alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:  # another user's process (the CI runner)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- lock files


_FLAGS = os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


def _plain(fd: int) -> int:
    """The fd when it is a plain file with one name (never a planted link, fifo, hard link), else OSError."""
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        os.close(fd)
        raise PermissionError("a slot file that is not a plain file")
    return fd


def _open(path: Path) -> int:
    fd = _plain(os.open(path, _FLAGS | os.O_CREAT, 0o660))
    if os.fstat(fd).st_uid == os.getuid():
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o660)  # the group (the CI runner's user) can take it too, whatever the umask
    return fd


def _try_lock(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _read(path: Path) -> dict:
    try:
        line = path.read_text(encoding="utf-8").strip()
        rec = json.loads(line) if line else {}
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(fd: int, rec: dict) -> None:
    data = (json.dumps(rec, sort_keys=True) + "\n").encode()
    os.ftruncate(fd, 0)
    os.pwrite(fd, data, 0)


def _held(path: Path) -> dict | None:
    """The holder's record while the lock on this file is held, else None (a probe; never keeps the lock)."""
    try:
        fd = _plain(os.open(path, _FLAGS))
    except OSError:
        return None
    try:
        if _try_lock(fd):
            fcntl.flock(fd, fcntl.LOCK_UN)
            return None
        return _read(path) or {"pid": 0, "tag": "?"}
    finally:
        os.close(fd)


def holders(kind: str, d: Path | None = None) -> list[dict]:
    """Who holds a `kind` slot now: [{slot, pid, tag, since, folder}]."""
    d = d or folder()
    out = []
    for f in sorted(d.glob(f"{kind}.*.lock")):
        idx = f.name[len(kind) + 1 : -len(".lock")]
        if not idx.isdigit():
            continue
        rec = _held(f)
        if rec is not None:
            out.append({"slot": int(idx), **rec})
    return out


def ci_job() -> dict | None:
    """The Mac CI runner's live job lock (lock.sh `heavy`): {pid, tag, since} or None."""
    h = SHARED / CI_LOCK / "holder"
    try:
        text = h.read_text(encoding="utf-8")
    except OSError:
        return None
    rec = dict(p.split("=", 1) for p in text.split() if "=" in p)
    try:
        pid = int(rec.get("pid", "0"))
    except ValueError:
        return None
    if not _alive(pid):
        return None
    with contextlib.suppress(OSError):
        if (
            time.time() - h.stat().st_mtime > CI_LOCK_TTL_S
        ):  # lock.sh's own limit: stale whatever its pid says
            return None
    return {"pid": pid, "tag": rec.get("tag", "ci"), "since": rec.get("since", "")}


# ---------------------------------------------------------------- taking a slot


class Slot:
    """A held slot; `release()` (or the end of the process) gives it back. `inherited`: an ancestor has it."""

    def __init__(self, kind: str, index: int | None, fd: int | None, path: Path | None, inherited=None):
        self.kind, self.index, self.fd, self.path, self.inherited = kind, index, fd, path, inherited

    def release(self) -> None:
        if self.fd is not None:
            with contextlib.suppress(OSError):
                os.ftruncate(self.fd, 0)
            with contextlib.suppress(OSError):
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


def inherited(kind: str, d: Path | None = None, table: dict[int, int] | None = None) -> dict | None:
    """The slot an ancestor of this process holds (or the CI job's lock for tests), else None."""
    mine = ancestors(table=table)
    for h in holders(kind, d):
        if h.get("pid") in mine:
            return h
    if kind == "tests":
        ci = ci_job()
        if ci and ci["pid"] in mine:
            return {"slot": None, **ci}
    return None


def _capacity(kind: str, lim: dict) -> int:
    """The places of this kind: browser runs, or test workers (test slots x workers each)."""
    n = lim[kind]
    if kind != "tests":
        return n
    if n >= 2 and ci_job():
        n -= 1  # the Mac CI job counts as one busy test slot
    return n * lim["workers"]


def _places(kind: str, rec: dict, lim: dict) -> int:
    """How many places a holder takes; a test record without a (sane) number is a whole slot."""
    if kind != "tests":
        return 1
    n = rec.get("workers")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else lim["workers"]


def _used(kind: str, d: Path, lim: dict) -> int:
    return sum(_places(kind, h, lim) for h in holders(kind, d))


def _waiters(kind: str, d: Path) -> list[tuple[int, int, int]]:
    """(0 for a `first` waiter else 1, since_ns, pid) of live waiters, in turn order; dead ones go."""
    out = []
    for f in d.glob(f"{kind}.wait.*"):
        pid = f.name.rsplit(".", 1)[-1]
        if not pid.isdigit():
            continue
        rec = _held(f)
        if rec is None:
            with contextlib.suppress(OSError):
                f.unlink()
            continue
        out.append((0 if rec.get("first") else 1, int(rec.get("since_ns") or 0), int(pid)))
    return sorted(out)


def _enter_line(kind: str, d: Path, rec: dict) -> tuple[Path, int]:
    """A locked waiter file with its record, made under a hidden name and renamed into place: other waiters
    never see it unlocked or empty."""
    me = rec["pid"]
    tmp = d / f".{kind}.wait.{me}.{time.time_ns()}"
    fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o660)
    if not _try_lock(fd):
        os.close(fd)
        raise OSError("a new waiter file could not be locked")
    _write(fd, rec)
    path = d / f"{kind}.wait.{me}"
    os.replace(tmp, path)
    return path, fd


def _count(n: int) -> str:
    return f"{n} worker{'' if n == 1 else 's'}"


def _busy_words(kind: str, d: Path) -> str:
    now = time.time()
    lim = limits(d)
    parts = []
    for h in holders(kind, d):
        mins = int((now - float(h.get("since") or now)) // 60)
        n = f"{_count(_places(kind, h, lim))}, " if kind == "tests" else ""
        parts.append(f"{h.get('tag') or '?'} (pid {h.get('pid')}, {n}{mins} min)")
    ci = ci_job() if kind == "tests" else None
    if ci:
        parts.append(f"Mac CI job (pid {ci['pid']})")
    return ", ".join(parts) or "nobody (a waiter before you goes first)"


def acquire(
    kind: str,
    tag: str,
    wait: bool = True,
    say=None,
    d: Path | None = None,
    poll: float = POLL_S,
    timeout: float | None = None,
    first: bool = False,
    workers: int | None = None,
) -> Slot | None:
    """Take a `kind` slot for this process. Returns a Slot (maybe `inherited` from an ancestor), or None when
    `wait` is False / `timeout` passed and none is free. Slots off: an empty Slot at once. `first`: this
    waiter goes before the others (the merge queue's own check: the queue is the bottleneck). `workers`: the
    places of the test budget this run takes (None: a whole slot; never more than the budget)."""
    if kind not in KINDS:
        raise ValueError(f"unknown slot kind {kind!r} ({', '.join(KINDS)})")
    if off():
        return Slot(kind, None, None, None)
    d = d or folder()
    table = _table()
    if not table:  # the process table can not be read: never wait (maybe for our own parent's slot)
        if say:
            say(f"orch: the process list can not be read; going on without a {kind} slot")
        return Slot(kind, None, None, None)
    got = inherited(kind, d, table)
    if got:
        return Slot(kind, None, None, None, inherited=got)
    me = os.getpid()
    wpath, wfd = _enter_line(kind, d, {"pid": me, "tag": tag, "since_ns": time.time_ns(), "first": first})
    start = time.monotonic()
    said = -SAY_EVERY_S
    try:
        while True:
            if os.fstat(wfd).st_nlink == 0:  # our place in line was removed: take a new one (at the end)
                with contextlib.suppress(OSError):
                    os.close(wfd)
                wpath, wfd = _enter_line(
                    kind, d, {"pid": me, "tag": tag, "since_ns": time.time_ns(), "first": first}
                )
            lim = limits(d)
            cap = _capacity(kind, lim)
            need = min(cap, _places(kind, {"workers": workers}, lim))
            line = _waiters(kind, d)
            if line and line[0][2] == me and _used(kind, d, lim) + need <= cap:
                for i in range(cap + 4):  # a planted file at one index never blocks the budget
                    path = d / f"{kind}.{i}.lock"
                    try:
                        fd = _open(path)
                    except OSError:  # a planted or foreign file: that slot is skipped, the others still count
                        continue
                    if _try_lock(fd):
                        rec = {"pid": me, "tag": tag, "since": time.time(), "folder": os.getcwd()}
                        _write(fd, {**rec, "workers": need} if kind == "tests" else rec)
                        return Slot(kind, i, fd, path)
                    os.close(fd)
            waited = time.monotonic() - start
            if not wait or (timeout is not None and waited >= timeout):
                return None
            if waited >= MAX_WAIT_S:
                if say:
                    say(f"orch: no {kind} slot after {int(waited // 60)} min; going on without one")
                return Slot(kind, None, None, None)
            if say and waited - said >= SAY_EVERY_S:
                who = _busy_words(kind, d)
                what = f"{_count(need)} of the test budget" if kind == "tests" else f"a {kind} slot"
                say(f"orch: waiting for {what} ({cap} on this computer), held by {who}")
                said = waited
            time.sleep(poll)
    finally:
        with contextlib.suppress(OSError):
            wpath.unlink()
        with contextlib.suppress(OSError):
            os.close(wfd)


def lower_priority(step: int = 10) -> None:
    """nice +10 for this process and what it starts later (never QoS background: ORCH-3615, writes wait)."""
    if not hasattr(os, "nice"):
        return
    with contextlib.suppress(OSError):
        cur = os.nice(0)
        if cur < step:
            os.nice(step - cur)


def status(d: Path | None = None) -> dict:
    d = d or folder()
    lim = limits(d)
    total, used = _capacity("tests", lim), _used("tests", d, lim)
    return {
        "folder": str(d),
        "off": off(),
        "limits": lim,
        "workers": {"total": total, "used": used, "free": max(0, total - used)},
        "ci_job": ci_job(),
        "held": {k: holders(k, d) for k in KINDS},
        "waiting": {k: [w[2] for w in _waiters(k, d)] for k in KINDS},
    }


# ---------------------------------------------------------------- command line


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    cmd = a.pop(0) if a else "status"
    if cmd == "status":
        st = status()
        if "--json" in a:
            print(json.dumps(st, sort_keys=True))
            return 0
        lim = st["limits"]
        print(f"Slots in {st['folder']}{' (turned off here)' if st['off'] else ''}: tests {lim['tests']} "
              f"(workers {lim['workers']} each), browser {lim['browser']}")  # fmt: skip
        w = st["workers"]
        print(f"  test workers: {w['used']} used, {w['free']} free of {w['total']}")
        for k in KINDS:
            hs = st["held"][k]
            print(f"  {k}: " + (", ".join(
                f"{h.get('tag')} pid {h.get('pid')}"
                + (f" ({_count(_places(k, h, lim))})" if k == "tests" else "") for h in hs) or "free")
                  + (f"; {len(st['waiting'][k])} waiting" if st["waiting"][k] else ""))  # fmt: skip
        if st["ci_job"]:
            print(f"  Mac CI job: pid {st['ci_job']['pid']} since {st['ci_job']['since']}")
        return 0
    if cmd == "set" and len(a) == 2 and a[1].isdigit():
        try:
            print(json.dumps(set_limit(a[0], int(a[1])), sort_keys=True))
        except ValueError as e:
            _say(f"orch hostslots: {e}")
            return 2
        return 0
    if cmd == "hold" and len(a) == 2:
        import threading

        def watch() -> (
            None
        ):  # the caller's pipe closed (it ended or died): give up the place in line or the slot
            with contextlib.suppress(Exception):
                sys.stdin.read()
            os._exit(0)

        threading.Thread(target=watch, daemon=True).start()
        acquire(a[0], a[1], say=_say)
        with contextlib.suppress(OSError):
            print("held", flush=True)
        threading.Event().wait()  # the watcher ends this process
        return 0
    if cmd == "run" and len(a) >= 4 and a[2] == "--":
        with acquire(a[0], a[1], say=_say):
            return subprocess.call(a[3:])
    _say(__doc__.split("\n\n")[-1])
    return 2


if __name__ == "__main__":
    sys.exit(main())
