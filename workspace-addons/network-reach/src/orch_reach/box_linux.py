"""One command in the closed sandbox of its ticket, on Linux (contracts/reach.md §5; ORCH-5233).

bubblewrap gives it a file system of its own (programs.py), its own processes, network and names; systemd gives it
fixed limits of memory, processor and number of processes. Its disk is a piece of memory of a fixed size. The command
starts only after orch looked that each of these really holds; where one does not, nothing runs.

A ticket's work folder lives between two commands as one packed file, which is never unpacked outside the sandbox."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import calls, door

MEMORY = 1024**3
PROCESSES = 128
PROCESSOR = 100  # per cent of one
WORK_BYTES = 256 * 1024**2
TMP_BYTES = 64 * 1024**2
OUT_MOST = 1024**2  # of standard output and of the error output each (contract §6)
START_S = 20
AFTER_S = 60  # to pack a work folder
_INSIDE = Path(__file__).with_name("box_inside.py")
_BINS = "/usr/bin:/bin:/usr/local/bin:/run/current-system/sw/bin"


@dataclass
class Outcome:
    why: str | None = None  # None: it ran to its end; timeout, no_sandbox, too_big, ended, off
    detail: str = ""  # for this computer's log only
    exit: int | None = None
    ms: int = 0
    out: bytes = b""
    err: bytes = b""
    cut: bool = False
    reached: list[dict] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    files: list[tuple[str, bytes]] = field(default_factory=list)


class NoSandbox(Exception):
    """This computer cannot give the sandbox the contract asks for; the text is for the person."""


def _program(name: str, package: str) -> str:
    exe = shutil.which(name, path=_BINS)
    if exe is None:
        raise NoSandbox(
            f"The program {name} is missing. Someone with admin rights installs {package}, then try again."
        )
    return exe


class _Reader(threading.Thread):
    """Reads one output to its end and keeps its start."""

    def __init__(self, fd: int):
        super().__init__(daemon=True)
        self.fd, self.data, self.cut = fd, bytearray(), False
        self.start()

    def run(self) -> None:
        with contextlib.suppress(OSError), open(self.fd, "rb", buffering=0) as f:
            while part := f.read(64 * 1024):
                room = OUT_MOST - len(self.data)
                self.data += part[:room]
                self.cut = self.cut or len(part) > room


def _memory_file(text: bytes) -> int:
    fd = os.memfd_create("orch-reach")
    os.write(fd, text)
    os.lseek(fd, 0, os.SEEK_SET)
    return fd


def _helper(job: str, ns: int, ask: dict, *more: int, **how) -> subprocess.CompletedProcess:
    argv = [sys.executable, "-I", "-S", str(_INSIDE), job, str(ns), json.dumps(ask), *map(str, more)]
    r = subprocess.run(
        argv, pass_fds=(ns, *more), stderr=subprocess.PIPE, timeout=AFTER_S, check=False, **how
    )
    if r.returncode:
        said = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise NoSandbox(f"The sandbox could not be set up ({said[-1][:200] if said else job}).")
    return r


def _limits_hold(pid: int) -> None:
    """The limits as the system itself has them for this process, not as orch asked for them."""
    try:
        path = Path(f"/proc/{pid}/cgroup").read_text(encoding="ascii").strip().rpartition("::")[2]
        at = Path("/sys/fs/cgroup", path.lstrip("/"))
        got = [(at / n).read_text(encoding="ascii").split()[0] for n in ("memory.max", "pids.max", "cpu.max")]
        good = 0 < int(got[0]) <= MEMORY and 0 < int(got[1]) <= PROCESSES and int(got[2]) > 0
    except (OSError, ValueError, IndexError):
        good = False
    if not good:
        raise NoSandbox(
            "This computer does not let orch limit memory, processor and processes of a sandbox. It needs a Linux "
            "with systemd and a signed-in session of this account (loginctl enable-linger), then try again."
        )


class _Box:
    """The running sandbox: made, looked at, let go, stopped."""

    def __init__(self, system: Path, command: str, env: dict[str, str], ways: list[door.Way], name: str):
        bwrap = _program("bwrap", "bubblewrap")
        systemd = _program("systemd-run", "systemd")
        if (closed := calls.rules()) is None:
            raise NoSandbox(
                "orch does not know this computer's processor well enough to close a sandbox on it."
            )
        self.door: door.Door | None = None
        self.ns: dict[str, int] = {}
        self.pid = 0
        self.go_r, self.go = os.pipe()
        said_r, said_w = os.pipe()
        data = [
            _memory_file(x)
            for x in (door.hosts_file(ways).encode(), b"nameserver 127.0.0.53\n", command.encode(), closed)
        ]
        args = [
            "--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try",
            "--disable-userns", "--die-with-parent", "--new-session", "--uid", "1000", "--gid", "1000",
            "--hostname", "reach", "--cap-drop", "ALL", "--clearenv",
            "--ro-bind", str(system), "/", "--proc", "/proc", "--dev", "/dev",
            "--size", str(WORK_BYTES), "--tmpfs", "/work", "--size", str(TMP_BYTES), "--tmpfs", "/tmp",
            "--ro-bind-data", str(data[0]), "/etc/hosts", "--ro-bind-data", str(data[1]), "/etc/resolv.conf",
            "--ro-bind-data", str(data[2]), "/run/orch/command", "--chdir", "/work",
            "--seccomp", str(data[3]),
            "--json-status-fd", str(said_w), "--block-fd", str(self.go_r),
        ]  # fmt: skip
        own = {"PATH": "/usr/bin:/bin", "HOME": "/work", "TMPDIR": "/tmp", "LANG": "C.UTF-8", "USER": "reach"}
        for k, v in {**env, **own}.items():
            args += ["--setenv", k, v]
        # by a handle, never as arguments: any account of this computer could read a login there
        opts = _memory_file(b"\0".join(a.encode() for a in args) + b"\0")
        argv = [
            systemd, "--user", "--scope", "--quiet", "--collect", f"--unit={name}",
            "-p", f"MemoryMax={MEMORY}", "-p", "MemorySwapMax=0", "-p", f"TasksMax={PROCESSES}",
            "-p", f"CPUQuota={PROCESSOR}%", "--",
            bwrap, "--args", str(opts), "--", "/bin/sh", "/run/orch/command",
        ]  # fmt: skip
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        keep = {
            k: v
            for k, v in os.environ.items()
            if k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "PATH")
        }
        keep.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        inherit = (opts, *data, said_w, self.go_r)
        try:
            self.p = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=out_w,
                stderr=err_w,
                pass_fds=inherit,
                env=keep,
                cwd="/",
            )
        finally:
            for fd in (*inherit, out_w, err_w):
                os.close(fd)
        self.out, self.err = _Reader(out_r), _Reader(err_r)
        self._said = said_r

    def _child(self) -> int:
        """The number of the sandbox's first process, once bubblewrap says it."""
        os.set_blocking(self._said, False)
        text, until = b"", time.monotonic() + START_S
        while time.monotonic() < until:
            with contextlib.suppress(BlockingIOError):
                part = os.read(self._said, 4096)
                text += part
                if not part:
                    break
            for line in text.splitlines():
                with contextlib.suppress(ValueError):
                    if pid := json.loads(line).get("child-pid"):
                        return int(pid)
            time.sleep(0.01)
        raise self._not_started()

    def _not_started(self) -> NoSandbox:
        self.kill()
        self.err.join(2)
        said = " ".join(bytes(self.err.data).decode("utf-8", "replace").split())
        return NoSandbox(f"The sandbox did not start on this computer ({said[:300] or 'no answer'}).")

    def ready(self, work: Path | None, ways: list[door.Way]) -> None:
        """Everything the command must not run without; it still waits."""
        self.pid = self._child()
        inside = f"/proc/{self.pid}/root/run/orch/command"
        until = time.monotonic() + START_S
        while not os.path.exists(inside):  # the last thing bubblewrap puts there
            if time.monotonic() > until or self.p.poll() is not None:
                raise self._not_started()
            time.sleep(0.005)
        for kind in ("mnt", "net", "pid", "ipc"):
            p = f"/proc/{self.pid}/ns/{kind}"
            if os.readlink(p) == os.readlink(f"/proc/self/ns/{kind}"):
                raise NoSandbox("The sandbox is not closed on this computer.")
            if kind in ("mnt", "net"):
                self.ns[kind] = os.open(p, os.O_RDONLY)
        _limits_hold(self.pid)
        here, there = socket.socketpair()
        with here, there:
            ask = {"listen": [list(w.inside) for w in ways]}
            _helper("net", self.ns["net"], ask, stdin=subprocess.DEVNULL, stdout=there)
            _, fds, _, _ = socket.recv_fds(here, 16, len(ways) + 1)
        if len(fds) != len(ways) + 1:
            raise NoSandbox("The sandbox's network could not be set up.")
        self.door = door.Door(ways, [socket.socket(fileno=f) for f in fds])
        if work is not None and work.exists():
            with open(work, "rb") as f:
                _helper("put", self.ns["mnt"], {}, stdin=f, stdout=subprocess.DEVNULL)

    def let_go(self) -> None:
        os.write(self.go, b"1")

    def kill(self) -> None:
        """Its first process takes every other one of the sandbox with it."""
        for pid in (self.pid, self.p.pid):
            if pid:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.p.wait(10)

    def take(self, files: list[str], work: Path | None, most: int) -> tuple[list[tuple[str, bytes]], bool]:
        """The wanted files, and whether they were too big. The work folder goes into its packed file."""
        ask = {"files": files, "most": most, "work": 2 * WORK_BYTES}
        folder = work.parent if work else Path(tempfile.gettempdir())
        fd, tmp = tempfile.mkstemp(prefix=".work-", dir=folder)
        try:
            r = _helper("get", self.ns["mnt"], ask, fd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
            head, _, rest = r.stdout.partition(b"\n")
            said = json.loads(head)
            if work is not None and said["kept"]:
                os.replace(tmp, work)
        finally:
            os.close(fd)
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
        out, at = [], 0
        for name, size in said["files"]:
            out.append((name, rest[at : at + size]))
            at += size
        return out, said["too_big"]

    def close(self) -> None:
        self.kill()
        if self.door is not None:
            self.door.close()
        for t in (self.out, self.err):
            t.join(5)
        for fd in (self.go, self._said, *self.ns.values()):
            with contextlib.suppress(OSError):
                os.close(fd)
        self.ns = {}


def run(
    system: Path,
    command: str,
    addresses: list[str],
    *,
    name: str,
    env: dict[str, str] | None = None,
    timeout_s: float = 120,
    files: list[str] = (),
    files_most: int = 0,
    work: Path | None = None,
    stop: Callable[[], str | None] = lambda: None,
) -> Outcome:
    """Run one command. `stop` is asked several times a second and says why it must end, at once."""
    o, box = Outcome(), None
    began = time.monotonic()
    try:
        ways = door.ways(addresses)
        box = _Box(system, command, env or {}, ways, name)
        box.ready(work, ways)
        if why := stop():
            o.why = why
            return o
        began = time.monotonic()
        box.let_go()
        while (code := box.p.poll()) is None:
            o.why = stop() or ("timeout" if time.monotonic() - began >= timeout_s else None)
            if o.why:
                box.kill()
                break
            time.sleep(0.05)
        o.ms = int((time.monotonic() - began) * 1000)
        box.kill()
        box.door.close()
        if o.why in (None, "timeout"):
            o.exit = None if o.why else (128 - code if code < 0 else code)
            o.files, big = box.take(list(files), work, files_most)
            if big and o.why is None:
                o.why = "too_big"
    except NoSandbox as e:
        o.why, o.detail = "no_sandbox", str(e)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        o.why, o.detail = "no_sandbox", f"The sandbox could not be used ({type(e).__name__}: {e})."
    finally:
        if box is not None:
            box.close()
            o.out, o.err = bytes(box.out.data), bytes(box.err.data)
            o.cut = box.out.cut or box.err.cut
            if box.door is not None:
                o.reached, o.names = box.door.reached(), list(box.door.names)
    return o


def why_not(system: Path) -> str | None:
    """None when this computer gives the whole sandbox; else one or two sentences for the person."""
    if os.geteuid() == 0:
        return "Network reach does not run as the administrator (root). Use an ordinary account."
    o = run(
        system,
        "test $(id -u 2>/dev/null || echo 1000) = 1000 && echo yes",
        [],
        name=f"orch-reach-look-{os.getpid()}",
    )
    if o.why or o.out.strip() != b"yes":
        return (
            o.detail
            or f"The sandbox did not work on this computer ({o.err[:200].decode('utf-8', 'replace').strip()})."
        )
    return None
