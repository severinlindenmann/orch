"""One permanent background process per workspace that answers orch commands for the others (ORCH-4725).

The dashboard, Automation (with its relay long poll) and the other long-running add-ons ask orch something all
day. Automation alone started about 15,000 `orch ... --json` processes a day in a workspace where nobody
worked, and each server kept warm workers of its own. Now they all ask this one process, which answers from
one shared
set of warm workers (orch.readworker).

Nobody has to know it exists. It is only a faster way to the same answer:
- the first long-running caller starts it (START_AFTER: a command that ends at once never does), and does not
  wait for it: that call is answered the way it was before;
- when it does not run, crashed, hangs or is an older one, the caller does what it did before: its own worker,
  else its own process. It is started again, after 30 s, then less often, up to every 10 min;
- one per workspace: it holds .orch/run/resident/run.lock as long as it lives, and the system gives the lock
  back whatever ends it;
- it ends itself when its last caller is gone, when orch's files changed (an update) and when the workspace
  folder is gone. `orch stop` ends it too.

What it runs: reads (what the callers of orch.readworker ask), and the POLLS below, which may save something.
A read whose answer got lost is asked again by the caller. A poll that was taken is never run a second time:
its answer is LOST and the caller's next round asks again. Every other command keeps its own process.

Wire format: the terminal host's local socket or named pipe and its key check (orch.ptyhost: only this user,
and both sides prove they know the key). JSON, one request at a time per connection, which the caller keeps
open:
  request  {"root", "argv": [...], "env": {...}, "timeout": s, "wait": true for the relay long poll}
  answers  {"taken": true}, then {"code": <exit code or null: not answered>, "out": "<stdout>"}
           ("ran": false with it: no worker was free, the command never ran)
A caller that hangs up ends its request."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Connection, Listener, answer_challenge, deliver_challenge
from pathlib import Path

from orch import ptyhost

OFF = "ORCH_NO_RESIDENT"  # set: never used and never started (the test runners)
START_AFTER = 20.0  # a process that has asked for this long is a long-running one: it may start the resident
TAKEN_WAIT = 5.0  # seconds until a request must be taken; later the resident counts as hanging
ANSWER_MORE = 10.0  # the caller waits this much longer than the command may take
KEEP = 4  # open connections a caller keeps
RETRY_FIRST, RETRY_MAX = 30.0, 600.0  # seconds between two starts by one caller, doubled each time
HANGS = 3  # not taken this many times in a row: the caller ends the hanging process
END_AFTER = 5.0  # seconds without a caller until it ends
LOOK_EVERY = 5.0  # seconds between two looks at its callers
FILES_EVERY = 30.0  # seconds between two looks at its files (about 250 of them)
GONE_EVERY = 0.5  # seconds between two looks whether a waiting caller is stopping
MAX_TIMEOUT = 300.0

LOST = (124, "")  # a poll that was taken and whose answer did not come: never run again for the same call
# Commands that may save something and are safe to ask for again a round later (first words of the argv).
POLLS = (
    ("relay", "inbox"),
    ("relay", "pickups", "--waiting"),
    ("relay", "webhook", "released", "--json"),
    ("chat", "sort"),
    ("chat", "daily"),
    ("diag", "tickets"),
    ("doctor", "soon"),
    ("skill", "review-due"),
    ("run", "own-passes", "--from"),
    ("run", "to-read", "--relay"),
    ("run", "to-read", "--json"),
)
_SELF = ["-I", "-P", "-m", "orch.resident"]
_serving = False  # this process is the resident: it asks its own workers


def is_poll(argv: list[str]) -> bool:
    return any(tuple(argv[: len(p)]) == p for p in POLLS)


def _name(root: Path) -> str:
    """The address name: this workspace and this install (another orch never answers for this one)."""
    text = f"{os.path.realpath(root)}\0{os.path.realpath(sys.prefix)}"
    return "bg-" + hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:24]


def _dir(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "resident"


def _is_link(p: Path) -> bool:
    """A symbolic link, or a Windows junction (Path.is_junction needs Python 3.12)."""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    reparse = getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISLNK(st.st_mode) or bool(reparse and getattr(st, "st_reparse_tag", 0) == 0xA0000003)


def _made_dir(root: Path) -> Path:
    """The folder, made for this user only. Refused when it or a folder above it in .orch is a link (or a
    Windows junction): a workspace from someone else must not lead these files somewhere else."""
    d = _dir(root)
    for p in (d.parent.parent, d.parent, d):
        if p != d.parent.parent:
            with contextlib.suppress(FileExistsError):
                os.mkdir(p, 0o700)
        if _is_link(p) or not p.is_dir():
            raise OSError(f"{p} is a link or no folder: not used")
    return d


def _open_log(p: Path):
    """The log, emptied; a link in its place is refused."""
    if p.is_symlink():
        raise OSError(f"{p} is a link: not used")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(p, flags, 0o600), "wb")


def _env(environ=None) -> dict:
    """The caller's environment without what differs per process and says nothing to a command, so that the
    callers of one kind share their workers."""
    from orch import readworker

    env = readworker.worker_env(environ)
    drop = ("_", "SHLVL", "PWD", "OLDPWD", "ORCH_ROOT")
    return {k: v for k, v in env.items() if k not in drop and not k.endswith("_NONCE")}


# --- the caller's side ---


class _Link:
    """This process's connections to one workspace's resident, and when it may try again."""

    def __init__(self, root: Path):
        self.root, self.name = Path(root), _name(root)
        self.lock = threading.Lock()
        self.free: list[Connection] = []
        self.first = time.monotonic()
        self.next_start = 0.0
        self.pause = RETRY_FIRST
        self.hangs = 0
        self.rest_until = 0.0  # it hung: not asked before this

    def dial(self) -> Connection | None:
        """A new connection, or None. In a thread of its own: the key check has no time limit, and a hanging
        resident must not hold the caller."""
        got: list = []
        late = threading.Event()

        def go() -> None:
            conn = None
            with contextlib.suppress(OSError, EOFError, ValueError, AuthenticationError):
                key = ptyhost._read_key(self.name)
                if key is not None:
                    conn = Client(ptyhost.address(self.name), family=ptyhost._family(), authkey=key)
            with self.lock:
                if not late.is_set():
                    got.append(conn)
                    return
            if conn is not None:
                conn.close()

        t = threading.Thread(target=go, daemon=True, name="orch-resident-dial")
        t.start()
        t.join(TAKEN_WAIT)
        with self.lock:
            if got:
                return got[0]
            late.set()
        self.hung()
        return None

    def hung(self) -> None:
        self.hangs += 1
        self.rest_until = time.monotonic() + RETRY_FIRST
        if self.hangs >= HANGS:
            self.hangs = 0
            with contextlib.suppress(Exception):
                stop(self.root)

    def well(self) -> None:
        self.hangs, self.pause, self.next_start = 0, RETRY_FIRST, 0.0

    def maybe_start(self) -> None:
        """Start it in the background when this caller is a long-running one and it is time for a try."""
        now = time.monotonic()
        with self.lock:
            if now - self.first < START_AFTER or now < self.next_start:
                return
            self.next_start = now + self.pause
            self.pause = min(self.pause * 2, RETRY_MAX)
        with contextlib.suppress(Exception):  # not started: the caller answers itself, as before
            start(self.root)

    def ask(self, request: dict, timeout: float, gone=None) -> tuple[str, tuple[int, str] | None]:
        """("answered", (code, out) or None: its worker was ended), or one of "not taken", "not run" (no
        worker was free), "lost" and "hung" with None."""
        while True:
            with self.lock:
                conn = self.free.pop() if self.free else None
            kept = conn is not None
            conn = conn or self.dial()
            if conn is None:
                return "not taken", None
            state, got = self._ask(conn, request, timeout, gone)
            if state in ("answered", "not run"):
                self.well()
                with self.lock:
                    if len(self.free) < KEEP:
                        self.free.append(conn)
                        return state, got
            conn.close()
            if state == "not taken" and kept:
                continue  # a kept connection to one that ended since: the next one, at last a new one
            return state, got

    def _ask(self, conn: Connection, request: dict, timeout: float, gone):
        taken = False
        try:
            ptyhost._send(conn, request)
            if not conn.poll(TAKEN_WAIT):
                self.hung()
                return "hung", None
            taken = ptyhost._recv(conn).get("taken") is True
            if not taken:
                return "not taken", None
            end = time.monotonic() + timeout + ANSWER_MORE
            while not conn.poll(GONE_EVERY if gone else max(0.0, end - time.monotonic())):
                if time.monotonic() >= end or (gone and gone()):
                    return "lost", None
            answer = ptyhost._recv(conn)
            code, out = answer.get("code"), answer.get("out")
            if answer.get("ran") is False:
                return "not run", None
        except (OSError, EOFError, ValueError, AttributeError):
            return ("lost" if taken else "not taken"), None
        if type(code) is int and isinstance(out, str):
            return "answered", (code, out)
        return "answered", None  # taken, and no worker could answer it


_LINKS: dict[str, _Link] = {}
_LINKS_LOCK = threading.Lock()


def _link(root: Path) -> _Link:
    with _LINKS_LOCK:
        key = _name(root)
        if key not in _LINKS:
            _LINKS[key] = _Link(Path(root))
        return _LINKS[key]


def ask(
    root: Path, argv: list[str], *, timeout: float = 10.0, environ=None, wait: bool = False, gone=None
) -> tuple[int, str] | None:
    """(exit code, stdout) of `orch <argv>` answered by the workspace's resident; None: not answered there,
    the caller answers it the way it did before. A poll that was taken is LOST instead, never None.
    `gone()` true:
    the caller stops waiting and its request is ended."""
    if _serving or os.environ.get(OFF):
        return None
    link = _link(root)
    if time.monotonic() < link.rest_until:
        return None
    request = {
        "root": os.path.realpath(root),
        "argv": list(argv),
        "env": _env(environ),
        "timeout": timeout,
        "wait": wait,
    }
    state, got = link.ask(request, timeout, gone)
    if got is not None:
        return got
    if state == "not taken":
        link.maybe_start()
        return None
    if state == "not run":
        return None
    # "hung": it may still take the request later; "answered" without an answer: a worker had it and was ended
    return LOST if is_poll(argv) else None


def hang_up() -> None:
    """Close every kept connection of this process (tests)."""
    with _LINKS_LOCK:
        links = list(_LINKS.values())
        _LINKS.clear()
    for link in links:
        with link.lock:
            free, link.free = link.free, []
        for conn in free:
            conn.close()


# --- start and stop ---


def start(root: Path) -> None:
    """Start the workspace's resident; one that already runs keeps its lock and the new one ends at once."""
    from orch import procs

    root = Path(os.path.realpath(root))
    d = _made_dir(root)
    env = {**os.environ, "ORCH_ROOT": str(root)}
    env.pop("ORCH_ADDON", None)  # it belongs to no add-on; each request brings its caller's
    with _open_log(d / "resident.log") as log:  # the last start's words, for a look after a crash
        procs.service_start(
            root,
            [sys.executable, *_SELF, "--dir", str(root)],
            start=subprocess.Popen,
            cwd=root,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
            **procs.background_popen_kwargs(),
        )


def running_pid(root: Path) -> int | None:
    """The pid of this workspace's resident: the recorded process, still running and still the same one."""
    from orch import procs, services

    try:
        rec = json.loads((_dir(root) / "resident.json").read_text(encoding="utf-8"))
        pid, started = rec["pid"], rec["started"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if type(pid) is not int or not started:
        return None
    # both looks: Windows keeps an ended process's start time while anyone holds a handle to it (ORCH-4805)
    if not services.pid_alive(pid) or procs.pid_started(pid) != started:
        return None
    return pid


def stop(root: Path) -> bool:
    """End the workspace's resident (its workers end with it). True when one was running."""
    from orch import procs

    pid = running_pid(root)
    if pid is None or pid == os.getpid():
        return False
    return procs.stop_tree(pid, verified=lambda: running_pid(root) == pid)


# --- the process itself ---


def _hung_up(conn: Connection) -> bool:
    """Whether the caller left. It says nothing while it waits, so something to read is its end; on Windows
    the look itself fails with an error once the other side is closed (ORCH-4805)."""
    try:
        return conn.poll(0)
    except OSError:
        return True


def _files_mark() -> str:
    """Changes when an update replaces orch's files."""
    h = hashlib.sha256()
    base = Path(__file__).resolve().parent
    try:
        with os.scandir(base) as entries:
            for e in sorted((e for e in entries if e.name.endswith(".py")), key=lambda e: e.name):
                st = os.stat(e.path)
                h.update(f"{e.name}\0{st.st_size}\0{st.st_mtime_ns}\0{st.st_ino}\n".encode())
    except OSError:
        return "gone"
    return h.hexdigest()


class Resident:
    def __init__(self, root: Path):
        self.root = Path(os.path.realpath(root))
        self.name = _name(self.root)
        self.lock = threading.Lock()
        self.callers = 0
        self.busy = 0
        self.alone_since = time.monotonic()
        self.mark = _files_mark()
        self.files_at = time.monotonic()

    def serve(self) -> int:
        from orch import procs

        d = _made_dir(self.root)
        with procs.file_lock(d / "run.lock", wait=0.5) as got:
            if not got:
                return 0  # one runs already
            address = ptyhost.address(self.name)
            if os.name != "nt":
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(address)  # left by one that was killed: the lock says nobody listens there
            listener = Listener(address, family=ptyhost._family(), backlog=ptyhost.LISTEN_QUEUE)
            self.key = ptyhost._new_key(self.name)
            me = {"pid": os.getpid(), "started": procs.pid_started(os.getpid())}
            procs.write_text_atomic(d / "resident.json", json.dumps(me))
            self.alone_since = time.monotonic()
            threading.Thread(target=self._accept, args=(listener,), daemon=True).start()
            try:
                while not self._should_end():
                    time.sleep(LOOK_EVERY)
            finally:
                self._leave(address, d)
        return 0

    def _accept(self, listener: Listener) -> None:
        while True:
            try:
                conn = listener.accept()
            except (OSError, EOFError):
                time.sleep(0.05)
                continue
            threading.Thread(target=self._caller, args=(conn,), daemon=True).start()

    def _should_end(self) -> bool:
        from orch import readworker

        readworker.end_idle()
        if not (self.root / ".orch").is_dir():
            return True
        with self.lock:
            if self.callers == 0 and time.monotonic() - self.alone_since >= END_AFTER:
                return True
            busy = self.busy
        # an update: new requests are not taken from here on (_caller), the ones at work get their answer
        if self.mark != "old" and time.monotonic() - self.files_at >= FILES_EVERY:
            self.files_at = time.monotonic()
            if _files_mark() != self.mark:
                self.mark = "old"
        return self.mark == "old" and busy == 0

    def _leave(self, address: str, d: Path) -> None:
        from orch import readworker

        for left in ([address] if os.name != "nt" else []) + [
            ptyhost._key_path(self.name),
            d / "resident.json",
        ]:
            with contextlib.suppress(OSError):
                os.unlink(left)
        readworker.stop_all()

    def _caller(self, conn: Connection) -> None:
        try:
            deliver_challenge(conn, self.key)
            answer_challenge(conn, self.key)
        except (OSError, EOFError, AuthenticationError):
            conn.close()
            return
        with self.lock:
            self.callers += 1
        try:
            while self._one(conn):
                pass
        except (OSError, EOFError, ValueError):
            pass  # the caller hung up
        finally:
            conn.close()
            with self.lock:
                self.callers -= 1
                self.alone_since = time.monotonic()

    def _one(self, conn: Connection) -> bool:
        """One request of this caller. False: the connection ends (a request that is not taken)."""
        from orch import readworker

        request = ptyhost._recv(conn)
        argv, env = request.get("argv"), request.get("env")
        if (
            request.get("root") != str(self.root)
            or not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv))
            or not (isinstance(env, dict) and all(isinstance(v, str) for v in env.values()))
        ):
            return False
        with self.lock:
            if self.mark == "old":
                return False
            self.busy += 1
        never: list[bool] = []
        try:
            ptyhost._send(conn, {"taken": True})
            got = readworker.run_here(
                self.root,
                argv,
                timeout=max(0.1, min(float(request.get("timeout") or 10.0), MAX_TIMEOUT)),
                environ={**env, "ORCH_ROOT": str(self.root)},
                wait=request.get("wait") is True,
                gone=lambda: _hung_up(conn),
                busy=lambda: never.append(True),
            )
            code, out = got if got is not None else (None, "")
            ptyhost._send(conn, {"code": code, "out": out, "ran": not never})
        finally:
            with self.lock:
                self.busy -= 1
        return True


def main(argv: list[str]) -> int:
    global _serving
    if len(argv) != 2 or argv[0] != "--dir":
        return 2
    _serving = True
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # `orch stop`: its workers end before it does
    return Resident(Path(argv[1])).serve()


if __name__ == "__main__":
    code = 1
    try:
        code = main(sys.argv[1:])
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    except Exception:
        import traceback

        traceback.print_exc()  # .orch/run/resident/resident.log
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)  # its threads wait for callers that are gone
