"""Background lifecycle with process identity and a fresh nonce challenge before signalling."""

from __future__ import annotations

import errno
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from orch import runfiles
from orch.runfiles import alive, valid_pid

from .server import DEFAULT_PORT

NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
SLOW = "slow"  # our recorded process, but no answer just now


def _dir(root: Path) -> Path:
    return runfiles.run_dir(root, "files")


def url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def mac(nonce: str, challenge: str) -> str:
    return hmac.new(nonce.encode(), challenge.encode(), hashlib.sha256).hexdigest()


def ident(port: int, challenge: str) -> dict | None:
    """The server's answer to a challenge: {"pid", "mac"} from GET /ready?c=<challenge>, or None. Straight to
    127.0.0.1, never through HTTP_PROXY (ORCH-5499)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/ready?c={challenge}", timeout=2) as r:
            data = json.loads(r.read(1024))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


ANSWER_WAIT = 10.0


def _wait_answer(port: int, pid: object) -> None:
    """Until the new server answers /ready at all (at most ANSWER_WAIT s, while the server pid from the ready file
    lives; on Windows the started process can be a launcher with another pid): a slow computer can take more than
    one 2-second try for its first answer. Any answer ends the wait at once, so a wrong nonce or pid is still
    refused right away by the check that follows."""
    end = time.monotonic() + ANSWER_WAIT
    while (
        time.monotonic() < end
        and valid_pid(pid)
        and alive(pid)
        and ident(port, secrets.token_hex(16)) is None
    ):
        time.sleep(0.25)


def _check(root: Path, pid: int, port: int, nonce: str, started: str | None) -> bool | str:
    """True: pid > 1, alive, started when recorded, our command for this folder (POSIX), and the server on `port`
    answers a fresh challenge with HMAC(nonce) and this pid. SLOW: all but an answer. Else False."""
    if not (valid_pid(pid) and alive(pid) and started and runfiles.proc_start(pid) == started):
        return False
    if os.name != "nt":
        cmd = runfiles.command(pid)
        if not runfiles.runs_args(cmd, ["-m", "orch_files", "--dir", str(root.resolve()), "serve"]):
            return False
    c = secrets.token_hex(16)
    got = ident(port, c)
    if got is None:
        return SLOW
    if got.get("pid") != pid or not isinstance(got.get("mac"), str):
        return False
    try:
        return hmac.compare_digest(got["mac"], mac(nonce, c))
    except TypeError:
        return False


def _is_ours(root: Path, pid: int, port: int, nonce: str, started: str | None) -> bool:
    return _check(root, pid, port, nonce, started) is True


def _settled(root: Path, rec: dict) -> bool | str:
    """_check, asked again while the server only answers slowly (at most ANSWER_WAIT s)."""
    end = time.monotonic() + ANSWER_WAIT
    while True:
        got = _check(root, rec["pid"], rec["port"], rec["nonce"], rec["started"])
        if got != SLOW or time.monotonic() >= end:
            return got
        time.sleep(0.25)


def _one_at_a_time(root: Path):
    """One start or stop at a time, over all processes: two starts at once made a second server that no
    record named, so `orch stop` never ended it."""
    from orch import statefile

    busy = "Files is being started or stopped. Try again in a moment."
    return statefile.locked(_dir(root) / "start.lock", wait=90.0, busy=busy, error=RuntimeError)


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


def running(root: Path, *, slow_ok: bool = False) -> dict | None:
    """Return the verified background process, or drop the stale file and return None. Our own process that
    only does not answer just now keeps its record (else the next stop misses it); only `slow_ok` callers
    (status) get it, with "slow": True, never as proven."""
    rec = _record(root)
    if rec:
        got = _is_ours(root, rec["pid"], rec["port"], rec["nonce"], rec["started"]) or _settled(root, rec)
        if got is True:
            return {"pid": rec["pid"], "port": rec["port"]}
        if got == SLOW:
            return {"pid": rec["pid"], "port": rec["port"], "slow": True} if slow_ok else None
    runfiles.remove(_dir(root) / "server.json")  # stale or not ours: ignored, rewritten on the next start
    return None


def write_ready(f: Path, port: int) -> None:
    """Child side: after bind, tell the starter which port and pid this server has (atomic)."""
    runfiles.write_json(f, {"pid": os.getpid(), "port": port})


def _preferred_port() -> int | None:
    """ORCH_PREFERRED_PORT (set by `orch start`: the port this service had last time), only when valid."""
    v = os.environ.get("ORCH_PREFERRED_PORT", "")
    return int(v) if v.isdigit() and 1024 <= int(v) < 65536 else None


def start(root: Path, port: int | None = None) -> dict:
    root = root.resolve()
    with _one_at_a_time(root):
        return _start(root, port)


def _start(root: Path, port: int | None) -> dict:
    """The child binds the port itself (8433, else any free one) and writes the bound port to a ready file;
    the start counts only when that port answers with this start's nonce and the child's pid."""
    root = root.resolve()  # --dir, cwd and ORCH_ROOT name one folder
    cur = running(root)
    if cur:
        return cur
    if not cur and _record(root):  # kept by running(): ours and busy, never start a second one
        raise RuntimeError("Files is busy and does not answer. Try again, or first: orch files stop")
    d = _dir(root)
    nonce = secrets.token_hex(16)
    ready = d / f"ready-{nonce[:12]}.json"
    from orch.procs import background_popen_kwargs, wait_port_free

    first = port or _preferred_port() or DEFAULT_PORT  # sticky: `orch start` passes this service's last port
    if not wait_port_free(first) and port:
        raise RuntimeError(f"Something else answers on port {port}; try again in a moment.")

    # -P: the workspace folder is never on the import path (a planted orch_files.py there is not run)
    root = root.resolve()
    cmd = [
        sys.executable,
        "-P",
        "-m",
        "orch_files",
        "--dir",
        str(root),
        "serve",
        "--ready-file",
        str(ready),
        *(["--port", str(port)] if port else ["--port", str(first), "--auto-port"]),
    ]
    from orch.procs import service_start  # ORCH-2409: the one door for a long-running start

    with runfiles.open_append(d / "server.log") as out:
        proc = service_start(
            root,
            cmd,
            start=subprocess.Popen,
            cwd=root,
            stdout=out,
            stderr=subprocess.STDOUT,
            env={**os.environ, "ORCH_ROOT": str(root.resolve()), "ORCH_FILES_NONCE": nonce},
            **background_popen_kwargs(),
        )
    try:
        end = time.time() + 15
        info = None
        while info is None:
            info = runfiles.read_json(ready)
            if info is None:
                if proc.poll() is not None:
                    raise RuntimeError("Files did not start. See .orch/run/files/server.log")
                if time.time() > end:
                    raise RuntimeError("Files did not start within 15 seconds.")
                time.sleep(0.1)
        pid, bound = info.get("pid"), info.get("port")
        started = runfiles.proc_start(pid) if valid_pid(pid) else None
        if isinstance(bound, int):
            _wait_answer(bound, pid)
        if not isinstance(bound, int) or not _is_ours(root, pid, bound, nonce, started):
            raise RuntimeError(f"Something else answers on port {bound}; Files was not started.")
    except RuntimeError:
        if proc.poll() is None:
            proc.terminate()  # our own child (never a pid read from a file)
        raise
    finally:
        runfiles.remove(ready)
    runfiles.write_json(d / "server.json", {"pid": pid, "port": bound, "nonce": nonce, "started": started})
    return {"pid": pid, "port": bound}


def refresh_in_background(root: Path) -> bool:
    """Bring the index up to date in a process of its own, which goes on when the search that asked for it is done
    (ORCH-4755). False when it was not started (this is background work itself, or enough runs already)."""
    from orch.procs import background_popen_kwargs, background_start

    root = root.resolve()
    with runfiles.open_append(_dir(root) / "index.log") as err:
        return background_start(
            root,
            [sys.executable, "-P", "-m", "orch_files", "--dir", str(root), "index", "--json"],
            env={**os.environ, "ORCH_ROOT": str(root)},
            light=True,
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=err,
            **background_popen_kwargs(),
        )


def stop(root: Path) -> str:
    """Return stopped, not running, or not verified; never signal an unverified process."""
    try:
        with _one_at_a_time(root):
            return _stop(root)
    except OSError as e:
        if e.errno != errno.ENOSPC:
            raise
        return _stop(root)  # a full disk takes no lock file; stopping needs no space (ORCH-5551)


def _stop(root: Path) -> str:
    from orch.procs import stop_tree

    rec = _record(root)
    if not rec:
        return "not running"
    if not alive(rec["pid"]):  # it crashed or the computer restarted: nothing runs (ORCH-5249)
        runfiles.remove(_dir(root) / "server.json")
        return "not running"

    def verified() -> bool:
        if _is_ours(root, rec["pid"], rec["port"], rec["nonce"], rec["started"]):
            return True
        # a server that hangs never answers: the recorded pid, start time and command line are enough then
        return _settled(root, rec) in (True, SLOW)

    if not stop_tree(rec["pid"], verified=verified):
        runfiles.remove(_dir(root) / "server.json")
        return "not verified"
    runfiles.remove(_dir(root) / "server.json")
    return "stopped"
