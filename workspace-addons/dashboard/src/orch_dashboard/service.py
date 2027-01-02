"""Background run: `orch dashboard start|stop|status`. Runtime files in .orch/run/dashboard/ (gitignored):
server.json {pid, port, nonce, started}, the ready file, server.log. A pid from there is signalled only when that
process started at the recorded moment, runs `-m orch_dashboard --dir <root>` (POSIX), and the server on the recorded
port proves it knows the nonce (HMAC of a fresh challenge; the nonce itself is never served) and names that pid."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from orch import runfiles
from orch.runfiles import alive, valid_pid

from . import sockets
from .remote import PORT_KEY  # [dashboard] port of .orch/config.toml: the dashboard always uses it
from .server import DEFAULT_PORT

NONCE_RE = re.compile(r"^[0-9a-f]{32}$")


def _dir(root: Path) -> Path:
    return runfiles.run_dir(root, "dashboard")


def url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


FALLBACK_BASE, FALLBACK_SPAN, FALLBACK_TRIES = 20000, 10000, 16


def fallback_ports(root: Path) -> list[int]:
    """The ports this workspace tries when 8420 belongs to another workspace: the same ones on every start,
    picked from the workspace folder, below every system's range of short-lived ports (macOS and Windows
    49152+, Linux 32768+). A port the system hands out (port 0) changes from start to start, and a new port
    is a new browser origin: the page's sign-in (cookie and page secret, both per port) would be gone after
    every restart."""
    h = int.from_bytes(hashlib.sha256(str(root.resolve()).encode("utf-8")).digest()[:4], "big")
    first = h % FALLBACK_SPAN
    return [FALLBACK_BASE + (first + i) % FALLBACK_SPAN for i in range(FALLBACK_TRIES)]


def mac(nonce: str, challenge: str) -> str:
    return hmac.new(nonce.encode(), challenge.encode(), hashlib.sha256).hexdigest()


def ident(port: int, challenge: str, wait: float = 2.0) -> dict | None:
    """The server's answer to a challenge: {"pid", "mac"} from GET /ready?c=<challenge>, or None. Straight to
    127.0.0.1, never through HTTP_PROXY (ORCH-3703: behind a company proxy the dashboard was never found)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/ready?c={challenge}", timeout=wait) as r:
            data = json.loads(r.read(1024))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


ANSWER_WAIT = 10.0  # s: how long a stop or a sign-in link asks a busy, recorded dashboard again
# A start of a new server: for its port (the ready file), then for its first answer. The first start on Windows after
# `orch addon add` or `orch update` reads everything for the first time and answered only after more than 12 s
# (ORCH-6462). An answer, right or wrong, ends the wait at once.
READY_WAIT = 30.0
FIRST_ANSWER_WAIT = 60.0


SLOW = "slow"  # the process is the recorded one, but its server gave no answer in time (busy computer)


def _check(root: Path, pid: int, port: int, nonce: str, started: str | None, wait: float = 2.0) -> bool | str:
    """True when it is ours (see _is_ours); SLOW when the process is the recorded one (pid, start time, command)
    and the server only gave no answer; else False."""
    if not (valid_pid(pid) and alive(pid) and started and runfiles.proc_start(pid) == started):
        return False
    if os.name != "nt":
        cmd = runfiles.command(pid)
        if not runfiles.runs_args(cmd, ["-m", "orch_dashboard", "--dir", str(root.resolve()), "serve"]):
            return False
    c = secrets.token_hex(16)
    got = ident(port, c, wait)
    if got is None:
        return SLOW
    if got.get("pid") != pid or not isinstance(got.get("mac"), str):
        return False
    try:
        return hmac.compare_digest(got["mac"], mac(nonce, c))
    except TypeError:
        return False


def _is_ours(root: Path, pid: int, port: int, nonce: str, started: str | None) -> bool:
    """pid > 1, alive, started when recorded, our command for this folder (POSIX), and the server on `port`
    answers a fresh challenge with HMAC(nonce) and this pid."""
    return _check(root, pid, port, nonce, started) is True


def _is_ours_patient(root: Path, rec: dict, wait: float | None = None) -> bool | str:
    """_check, asked again while the server only answers slowly (at most `wait` s, default ANSWER_WAIT): a stop
    never signals a process whose server did not prove the nonce. Each try stays open for the time that is left:
    a server that builds its first state answered after up to 5 s, and a try dropped after 2 s never heard it
    (ORCH-6486)."""
    end = time.monotonic() + (ANSWER_WAIT if wait is None else wait)
    while True:
        left = max(2.0, end - time.monotonic())
        got = _check(root, rec["pid"], rec["port"], rec["nonce"], rec["started"], left)
        if got != SLOW or time.monotonic() >= end:
            return got
        time.sleep(0.25)


def _record(root: Path) -> dict | None:
    d = runfiles.read_json(_dir(root) / "server.json")
    if not d:
        return None
    pid, port, nonce, started = d.get("pid"), d.get("port"), d.get("nonce"), d.get("started")
    if not (
        valid_pid(pid)
        and isinstance(port, int)
        and 0 < port < 65536
        and isinstance(nonce, str)
        and NONCE_RE.match(nonce)
        and isinstance(started, str)
    ):
        return None
    return {"pid": pid, "port": port, "nonce": nonce, "started": started}


def running(root: Path, *, slow_ok: bool = False, patient: bool = False) -> dict | None:
    """{pid, port} of THIS workspace's background dashboard, verified (see module doc); else None (file dropped).
    Our own recorded process whose server only answers slowly (ORCH-3703) keeps its record: `slow_ok` callers
    (start, status) get it with "slow": True so no second dashboard starts; others get None. `patient` asks again
    for up to ANSWER_WAIT s first (before a sign-in link is sent to that port)."""
    rec = _record(root)
    if not rec:
        runfiles.remove(_dir(root) / "server.json")
        return None
    got = (
        _is_ours_patient(root, rec)
        if patient
        else _check(root, rec["pid"], rec["port"], rec["nonce"], rec["started"])
    )
    if got is True:
        return {"pid": rec["pid"], "port": rec["port"]}
    if got == SLOW:  # our own busy process: never dropped, never proven either
        return {"pid": rec["pid"], "port": rec["port"], "slow": True} if slow_ok else None
    runfiles.remove(_dir(root) / "server.json")  # stale or not ours: ignored, rewritten on the next start
    return None


def write_ready(f: Path, port: int) -> None:
    """Child side: after bind, tell the starter which port and pid this server has (atomic)."""
    runfiles.write_json(f, {"pid": os.getpid(), "port": port})


# from here up the system hands out short-lived ports (Linux 32768+, macOS and Windows 49152+)
SYSTEM_PORTS = 32768


def _usable(port: int) -> int | None:
    """A last port worth keeping. One the system picked (from before the folder's own fallback ports,
    ORCH-2744) is not: the next start tries 8420 and then the folder's own ports, which stay the same."""
    return port if 1024 <= port < SYSTEM_PORTS else None


def _preferred_port() -> int | None:
    """ORCH_PREFERRED_PORT (set by `orch start`: the port this service had last time), only when valid."""
    v = os.environ.get("ORCH_PREFERRED_PORT", "")
    return _usable(int(v)) if v.isascii() and v.isdigit() else None


def _last_port(root: Path) -> int | None:
    """The port this dashboard had last time, for a start without `orch start`: a browser's sign-in belongs to
    the port, so on another one the login is lost (ORCH-6744)."""
    from orch import services

    from . import remote

    v = services.last_port(root, "dashboard")
    if not v:
        return None
    try:
        if remote._config() is not None and remote.saved_ports(root)[1] == v:
            return None  # since given to other computers: both sockets on it would fail
    except Exception:  # noqa: BLE001 - a broken settings file is reported by kept_port, not here
        return None
    return _usable(v)


def _remember(root: Path, port: int) -> None:
    from orch import services

    services.remember_port(root, "dashboard", port)


def kept_port(root: Path) -> int | None:
    """The port set with `orch dashboard start --port <n>` (kept across restarts), or None. A broken value
    raises remote.Invalid with the reason."""
    from . import remote

    config = remote._config()
    if config is None:
        return None
    try:
        table = config.read(root).get(remote.TABLE)
    except Exception as e:  # noqa: BLE001 - a broken settings file: its own plain reason (orch.errors.Refused)
        raise remote.Invalid(str(e)) from None
    v = table.get(PORT_KEY) if isinstance(table, dict) else None
    return None if v in (None, "") else remote._port(v)


def keep_port(root: Path, port: object) -> int | None:
    """Save the port this workspace's dashboard always uses; "auto" (or None) forgets it. Returns the saved
    port. Refuses a port that is not 1024-65535 or that other computers already use (remote listening)."""
    from . import remote

    config = remote._config()
    if config is None:
        raise remote.Invalid("This dashboard runs without orch; it cannot keep a port.")
    if port is None or str(port).strip().lower() == "auto":
        config.set_key(root, remote.TABLE, PORT_KEY, None)
        return None
    n = remote._port(port)
    if remote.saved_ports(root)[1] == n:
        raise remote.Invalid(
            f"Port {n} is the one other computers use; choose another port for this computer."
        )
    config.set_key(root, remote.TABLE, PORT_KEY, n)
    return n


def start(root: Path, port: int | None = None) -> dict:
    """The child binds the port itself (8420, else any free one) and writes the bound port to a ready file;
    the start counts only when that port answers with this start's nonce and the child's pid. A kept port
    ([dashboard] port) counts like `port`: that port or a clear error, never another one; a dashboard that
    runs on another port is started again on it."""
    root = root.resolve()  # --dir, cwd and ORCH_ROOT name one folder
    from orch import pagesession

    from . import remote

    if port is None:
        try:
            port = kept_port(root)
        except remote.Invalid as e:
            raise RuntimeError(f"{e} Fix it: orch dashboard start --port <number>, or --port auto.") from None
    cur = running(root, slow_ok=True)  # a busy one is ours too: never a second dashboard (ORCH-3703)
    if cur and cur.get("slow"):
        return {"pid": cur["pid"], "port": cur["port"]}
    prefer = None
    moved = bool(cur and port and cur["port"] != port)
    if (
        cur
        and not moved
        and not pagesession.restart_watch_only(runfiles.read_json(_dir(root) / "server.json"))
    ):
        end_others(root, keep=cur["pid"])  # a pile-up from before (ORCH-3967) ends with any start
        return cur
    if cur:  # a helper started it (watch-only) and this start is the person's, or its port changed: again
        stop(root)
        prefer = cur["port"]  # its old port first, any free one if that is not free yet
    # ORCH-3967: an old dashboard of this workspace whose record was lost (an older version, a lost server.json)
    # kept 8420 and the remote port, and every start added one more beside it on another port: end them first
    end_others(root)
    d = _dir(root)
    nonce = secrets.token_hex(16)
    ready = d / f"ready-{nonce[:12]}.json"
    from orch.procs import background_popen_kwargs, wait_port_free

    # sticky: `orch start` passes this service's last port; a watch-only restart tries the old one first
    first = port or prefer or _preferred_port() or _last_port(root) or DEFAULT_PORT
    if not wait_port_free(first) and port:
        if stale_holder(root, port):
            raise RuntimeError(
                f"Port {port} is held by an old dashboard of this workspace. "
                "Restart it in Settings, or: orch dashboard restart"
            )
        if pid := own_holder(root, port):
            raise RuntimeError(
                f"The dashboard itself (pid {pid}) already listens on port {port}. Close it where it runs "
                "(Ctrl+C), then: orch start"
            )
        raise RuntimeError(
            f"Port {port} is taken by another program. Stop that program, or choose another port: "
            "orch dashboard start --port <number>."
        )

    # -P: the workspace folder is never on the import path (a planted orch_dashboard.py there is not run)
    root = root.resolve()
    cmd = [
        sys.executable,
        "-P",
        "-m",
        "orch_dashboard",
        "--dir",
        str(root),
        "serve",
        "--ready-file",
        str(ready),
        *(["--port", str(port)] if port else ["--port", str(first), "--auto-port"]),
    ]
    from orch.procs import service_start  # ORCH-2409: the one door for a long-running start

    # there before the process is (still empty): another start or stop at this moment leaves it alone (_starting)
    runfiles.open_append(ready).close()
    try:
        with runfiles.open_append(d / "server.log") as out:
            proc = service_start(
                root,
                cmd,
                start=subprocess.Popen,
                cwd=root,
                stdout=out,
                stderr=subprocess.STDOUT,
                env={**os.environ, "ORCH_ROOT": str(root.resolve()), "ORCH_DASHBOARD_NONCE": nonce},
                **background_popen_kwargs(),
            )
    except BaseException:
        runfiles.remove(ready)
        raise
    try:
        end = time.time() + READY_WAIT
        info = None
        while info is None:
            info = runfiles.read_json(ready)
            if info is None:
                if proc.poll() is not None:
                    raise RuntimeError("The dashboard did not start. See .orch/run/dashboard/server.log")
                if time.time() > end:
                    raise RuntimeError(f"The dashboard did not start within {READY_WAIT:.0f} seconds.")
                time.sleep(0.1)
        pid, bound = info.get("pid"), info.get("port")
        started = runfiles.proc_start(pid) if valid_pid(pid) else None
        rec = {"pid": pid, "port": bound, "nonce": nonce, "started": started}
        ours = isinstance(bound, int) and _is_ours_patient(root, rec, FIRST_ANSWER_WAIT)
        if ours == SLOW:  # silence says nothing about who has the port: never "something else"
            raise RuntimeError(
                f"The dashboard did not answer within {FIRST_ANSWER_WAIT:.0f} seconds; try again: orch start"
            )
        if ours is not True:
            raise RuntimeError(f"Something else answers on port {bound}; the dashboard was not started.")
    except RuntimeError:
        if proc.poll() is None:
            proc.terminate()  # our own child (never a pid read from a file)
        raise
    finally:
        runfiles.remove(ready)
    runfiles.write_json(
        d / "server.json",
        {
            "pid": pid,
            "port": bound,
            "nonce": nonce,
            "started": started,
            "watch_only": pagesession.started_watch_only(dict(os.environ)),  # the child got this environment
        },
    )
    _remember(root, bound)
    return {"pid": pid, "port": bound}


def stop(root: Path) -> str:
    """ "stopped", "not running", or "not verified" (a pid file that is not our dashboard: nothing is signalled).
    Afterwards an old dashboard of this workspace that still holds one of its ports is ended too (end_stale):
    one whose record was lost or no longer verifies (an older version, a rewritten server.json, ORCH-3781)."""
    from orch.procs import stop_tree

    rec = _record(root)
    hint = rec["port"] if rec else None
    res = "not running"
    if rec and not alive(rec["pid"]):  # it crashed or the computer restarted: nothing runs (ORCH-5249)
        runfiles.remove(_dir(root) / "server.json")
    elif rec:
        seen: list = []

        def verified() -> bool:
            seen.append(_is_ours_patient(root, rec))
            return seen[-1] is True

        if stop_tree(rec["pid"], verified=verified):
            res = "stopped"
            if isinstance(hint, int):
                _remember(root, hint)  # also one an older version started: a restart keeps its port
            runfiles.remove(_dir(root) / "server.json")
        elif seen and seen[-1] == SLOW:
            # our own busy process keeps its record for the next stop and is never signalled (ORCH-3703)
            return "not verified"
        else:
            res = "not verified"
            runfiles.remove(_dir(root) / "server.json")
    ended = end_stale(root, hint)
    ended += end_others(
        root
    )  # both always: one found on a known port leaves the rest of a pile-up (ORCH-3967)
    if ended and res != "stopped":
        res = "stopped"
    return res


LSOF_WAIT = 10


def listeners(port: int) -> list[int] | None:
    """The pids that listen on TCP `port` and that this user may see (POSIX, lsof); None when it cannot be
    told (Windows, no lsof, lsof failed). Never used to end a process by itself: see stale_holder."""
    lsof = None if os.name == "nt" or sys.platform == "win32" else shutil.which("lsof")
    if not lsof:
        return None
    try:
        r = subprocess.run(
            [lsof, "-nP", f"-iTCP:{int(port)}", "-sTCP:LISTEN", "-t"],
            capture_output=True,
            text=True,
            timeout=LSOF_WAIT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if r.returncode not in (0, 1):  # 1: nothing listens
        return None
    return sorted({int(w) for w in r.stdout.split() if w.isdigit()})


def _dashboard_of(root: Path, pid: int) -> bool:
    """pid runs this workspace's dashboard server (`-m orch_dashboard --dir <root> serve`, whole words)."""
    if os.name == "nt" or sys.platform == "win32" or not (valid_pid(pid) and alive(pid)):
        return False
    return runfiles.runs_args(
        runfiles.command(pid), ["-m", "orch_dashboard", "--dir", str(root.resolve()), "serve"]
    )


def _cwd(pid: int) -> Path | None:
    """The folder pid runs in (POSIX), None when it cannot be told."""
    try:
        return Path(os.readlink(f"/proc/{pid}/cwd"))
    except OSError:
        pass
    lsof = sockets.system_program("lsof")
    if not lsof:
        return None
    try:
        r = subprocess.run(
            [lsof, "-a", "-p", str(int(pid)), "-d", "cwd", "-Fn"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=LSOF_WAIT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return next((Path(ln[1:]) for ln in r.stdout.splitlines() if ln[:1] == "n"), None)


def is_own(root: Path, pid: int) -> bool:
    """pid is this dashboard: this process, the background server of this workspace, or one a person runs by
    hand (`orch dashboard serve` carries no --dir: it runs in the workspace folder). Only for the words about a
    taken port, never a reason to end a process."""
    if pid == os.getpid() or _dashboard_of(root, pid):
        return True
    if os.name == "nt" or sys.platform == "win32" or not (valid_pid(pid) and alive(pid)):
        return False
    if not runfiles.runs_args(runfiles.command(pid), ["-m", "orch_dashboard", "serve"]):
        return False
    folder = _cwd(pid)
    return folder is not None and folder.resolve() == root.resolve()


def own_holder(root: Path, port: int) -> int | None:
    """The pid of this workspace's dashboard when only such processes (never the one asking) listen on `port`,
    else None."""
    pids = listeners(port)
    if not pids or os.getpid() in pids or not all(is_own(root, p) for p in pids):
        return None
    return pids[0]


def stale_holder(root: Path, port: int) -> list[int] | None:
    """The pids holding `port` when EVERY one of them is a dashboard of this workspace other than this process;
    [] when nothing listens; None when it cannot be told or anything else listens there (then nothing may be
    ended)."""
    pids = listeners(port)
    if pids is None:
        return None
    pids = [p for p in pids if p != os.getpid()]
    if not all(_dashboard_of(root, p) for p in pids):
        return None
    return pids


def _stale_ports(root: Path, hint: int | None) -> list[int]:
    """The ports an old dashboard of this workspace can hold: the recorded one, the kept one, the default."""
    from . import remote

    try:
        kept = kept_port(root)
    except remote.Invalid:
        kept = None
    return [p for p in dict.fromkeys((hint, kept, DEFAULT_PORT)) if isinstance(p, int)]


def end_stale(root: Path, hint: int | None = None) -> list[int]:
    """End the dashboards of this workspace that still listen on one of its ports without a valid record.
    Each pid is checked again right before its signal (still listening there, same start time, same command),
    so a pid the system reused is never signalled. Returns the pids that were ended."""
    from orch.procs import stop_tree, wait_port_free

    root = root.resolve()
    ended: list[int] = []
    for port in _stale_ports(root, hint):
        here = len(ended)
        for pid in stale_holder(root, port) or []:
            born = runfiles.proc_start(pid)
            if born and stop_tree(
                pid,
                verified=lambda pid=pid, port=port, born=born: (
                    runfiles.proc_start(pid) == born
                    and pid in (listeners(port) or [])
                    and _dashboard_of(root, pid)
                ),
            ):
                ended.append(pid)
        if len(ended) > here:
            wait_port_free(port)
    return ended


PS_WAIT = 10
EXIT_WAIT = 5.0
_run = subprocess.run  # tests patch this name, never the global subprocess.run (other threads use that)


def workspace_dashboards(root: Path) -> list[int] | None:
    """Every process of this user that runs this workspace's dashboard server (`-m orch_dashboard --dir <root>
    serve`, whole words), whatever port it holds and whatever version it runs (POSIX, from ps). None when it
    cannot be told (Windows, ps failed)."""
    if os.name == "nt" or sys.platform == "win32":
        return None
    try:
        r = _run(
            ["ps", "-ww", "-axo", "pid=,uid=,command="],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=PS_WAIT,
            check=False,
            env={**os.environ, "LC_ALL": "C.UTF-8"},  # as runfiles.command: a folder with an umlaut
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    folder = str(root.resolve())
    uid = os.getuid()
    out = []
    for line in r.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3 or not (parts[0].isdigit() and parts[1].isdigit()) or int(parts[1]) != uid:
            continue
        if runfiles.runs_args(parts[2], ["-m", "orch_dashboard", "--dir", folder, "serve"]) and not _starting(
            parts[2], root
        ):
            out.append(int(parts[0]))
    return sorted(set(out))


# s: a start is over by then (the ready file, then the first answer); an older file is a leftover
START_WAIT = READY_WAIT + FIRST_ANSWER_WAIT + 15


def _starting(cmd: str, root: Path) -> bool:
    """A start of this workspace still waits for this server (its ready file is there, made before the process):
    another start or stop running at the same moment never ends it (it is not in server.json yet)."""
    m = re.search(r" --ready-file (.+?/ready-[^/\s]+\.json)(?: |$)", cmd)  # the folder may have spaces
    if not m:
        return False
    f = Path(m.group(1))
    try:
        return f.parent == _dir(root) and time.time() - f.lstat().st_mtime < START_WAIT
    except OSError:
        return False


def _gone(pid: int, born: str, timeout: float = EXIT_WAIT) -> bool:
    """Wait until pid ended (or is another process now), at most `timeout` s: its ports are free again."""
    end = time.monotonic() + timeout
    while alive(pid) and runfiles.proc_start(pid) == born:
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def end_others(root: Path, keep: int | None = None) -> list[int]:
    """End every dashboard of this workspace but `keep` and this process (ORCH-3967: after updates up to 45 old
    ones ran, and the oldest kept the remote port). Each pid is checked again right before its signal (same
    start time, same command), so a pid the system reused is never signalled; then waited for, so the ports it
    held are free for the new one. Returns the pids that were ended."""
    from orch.procs import stop_tree

    root = root.resolve()
    ended: list[tuple[int, str]] = []

    def same(pid: int, born: str) -> bool:
        return runfiles.proc_start(pid) == born and _dashboard_of(root, pid)

    for pid in workspace_dashboards(root) or []:
        if pid in (keep, os.getpid()):
            continue
        born = runfiles.proc_start(pid)
        if born and stop_tree(pid, verified=lambda pid=pid, born=born: same(pid, born)):
            ended.append((pid, born))
    end = time.monotonic() + EXIT_WAIT  # one deadline for all of them: a pile of 45 never waits minutes
    left = [(pid, born) for pid, born in ended if not _gone(pid, born, max(0.0, end - time.monotonic()))]
    for pid, born in left:
        # A server has no handler for the stop signal: one that is still there has it blocked for good (a copy that
        # got stuck, see one_way_to_start) and would keep the port for ever (ORCH-6496)
        if os.name != "nt" and same(pid, born):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
            _gone(pid, born)
    return [pid for pid, _ in ended]


def one_way_to_start() -> None:
    """The server starts every program the same way (ORCH-6496). On Linux Python picks posix_spawn for some and
    vfork for others. posix_spawn holds a lock of the C library until the new program runs, and a vfork copy of
    this process waits for that lock with every signal blocked. A server that was stopped at that moment left the
    copy waiting for ever, with the server's command line and its port. Python's own switch turns posix_spawn off."""
    subprocess._USE_POSIX_SPAWN = False


SUPERSEDED_EVERY = 30.0  # s between two looks
SUPERSEDED_GRACE = 60.0  # s after this server's start: the start that made it writes server.json meanwhile
EXIT_AFTER = 10.0  # s after its shutdown a superseded server's process ends for sure


def superseded(root: Path, me: int | None = None) -> bool:
    """True when server.json names another live dashboard of this workspace (same start time, our command):
    a later start replaced this one, which then should end. No record or a stale one: False (never guess)."""
    me = os.getpid() if me is None else me
    rec = _record(root)
    if not rec or rec["pid"] == me:
        return False
    pid = rec["pid"]
    return bool(alive(pid) and runfiles.proc_start(pid) == rec["started"] and _dashboard_of(root, pid))


def folder_gone(root: Path) -> bool:
    """True when the workspace folder this server was started for is not there any more (moved or deleted)."""
    try:
        (root / ".orch").lstat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:  # not readable right now: never guess
        return False
    return False


def watch_superseded(root: Path, srv, every: float = SUPERSEDED_EVERY, grace: float = SUPERSEDED_GRACE):
    """A background dashboard that is no longer the recorded one shuts down by itself (ORCH-3967: dashboards
    piled up beside each other and an old one kept the remote port). So does one whose folder is gone at two looks
    in a row (ORCH-5507: after a move it kept the port, and `orch stop` in the new place cannot find it). Only
    for a server a start made (it has a nonce); a server a person runs in the foreground is left alone."""
    import threading

    if not os.environ.get("ORCH_DASHBOARD_NONCE"):
        return None
    root = root.resolve()

    def run():
        time.sleep(grace)
        missing = 0  # looks in a row that did not find the folder: one may be a disk that is just waking up
        while True:
            missing = missing + 1 if folder_gone(root) else 0
            try:
                gone = superseded(root)
            except Exception:  # noqa: BLE001 - a look that fails is no reason to end
                gone = False
            if gone or missing > 1:
                why = "A newer dashboard of this workspace runs" if gone else "The workspace folder is gone"
                print(f"{why}; this one ends.", flush=True)
                # the process ends even when a thread that is not a daemon still runs after the serve loop
                threading.Timer(EXIT_AFTER, os._exit, (0,)).start()
                srv.shutdown()
                return
            time.sleep(every)

    t = threading.Thread(target=run, daemon=True, name="superseded")
    t.start()
    return t
