"""Which terminal server (tmux) a workspace's live sessions run in, and whether it is still good (ORCH-5231).

A tmux server keeps running the program it was started from. When an update replaces tmux (Homebrew deletes
the old folder), the old server goes on with a program that is no longer on the disk. macOS then no longer
knows who is asking and can refuse everything started in it the workspace's folder: every live start died.
A server cannot change its program, and ending it would end the helpers in it. So the next start goes to a
FRESH server (another socket name) and the old one is left to its sessions until they are over.

.orch/run/terminal-server.json {"current": 2, "older": [1]} exists only after such a move: the numbers of this
folder's servers (_name). Without it there is one, runs_live.socket_name(root), as always.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

LOOK_SECONDS = 5  # each question to a server; one that does not answer in time is left as it is
_TARGET = re.compile(r"=(t_[a-z0-9]+)(?::|$)")
REASONS = {
    "removed": "its program was removed from this computer (tmux was updated or uninstalled)",
    "replaced": "its program was replaced by another version of tmux",
    "blind": "programs started in it cannot read this folder",
}


def _file(root: Path) -> Path:
    from orch import runs

    return runs.run_dir(root) / "terminal-server.json"


def _name(root: Path, n: int) -> str:
    """The socket of this folder's n-th server. All have the one shape the contract (run.schema.json) and the
    dashboard's terminal accept: orch-<8 hex digits>."""
    from orch import runs_live

    base = runs_live.socket_name(root)
    return base if n == 1 else "orch-" + hashlib.sha256(f"{base}#{n}".encode()).hexdigest()[:8]


def _numbers(root: Path) -> tuple[int, list[int]]:
    try:
        doc = json.loads(_file(root).read_text(encoding="utf-8"))
        current, older = doc["current"], doc["older"]
        if all(type(n) is int and n > 0 for n in [current, *older]):
            return current, [n for n in older if n != current]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 1, []


def _load(root: Path) -> tuple[str, list[str]]:
    current, older = _numbers(root)
    return _name(root, current), [_name(root, n) for n in older]


def _save(root: Path, current: int, older: list[int]) -> None:
    from orch import runs

    runs._atomic(_file(root), json.dumps({"current": current, "older": older}) + "\n")


def servers(root: Path) -> list[str]:
    """Every server that may hold a session of this workspace, the one new sessions go to first."""
    current, older = _load(root)
    return [current, *older]


def where(root: Path, tid: str) -> str:
    """The server this ticket's session is in; the current one when it has none."""
    from orch import runs, runs_live

    current, older = _load(root)
    if not older:
        return current
    with contextlib.suppress(Exception):
        sock = ((runs.read(root, tid) or {}).get("tmux") or {}).get("socket")
        if sock == current or sock in older:
            return sock
    for sock in older:  # the plain terminal has no run record: ask
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            r = runs_live.tmux(root, "has-session", "-t", f"={tid}", server=sock, timeout=LOOK_SECONDS)
            if r.returncode == 0:
                return sock
    return current


def for_args(root: Path, args: tuple[str, ...]) -> str:
    """The server a tmux command is for: the one with the session its -t names, else the current one."""
    for flag, value in zip(args, args[1:], strict=False):
        if flag == "-t" and (m := _TARGET.match(value)):
            return where(root, m.group(1))
    return _load(root)[0]


# ---------------------------------------------------------------- is a server still good?


_OTHER_PROTOCOL = re.compile(r"protocol version|too old for client", re.I)
_NO_SERVER = re.compile(r"no server running|error connecting", re.I)
MOST_BLIND = 2  # that many older servers and still no sight of the folder: another fresh one does not help


def _identity(root: Path, sock: str) -> tuple[int, str] | None:
    """(pid, version) of the server behind this socket; None when none runs or it does not answer. (0, "")
    for one that today's tmux cannot talk to at all."""
    from orch import runs_live

    try:
        r = runs_live.tmux(
            root, "list-sessions", "-F", "#{pid} #{version}", server=sock, timeout=LOOK_SECONDS
        )
        if r.returncode != 0:
            return (0, "") if _OTHER_PROTOCOL.search(r.stderr or "") else None
        pid, _, version = r.stdout.splitlines()[0].partition(" ")
        return int(pid), version.strip()
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def _program(pid: int) -> tuple[str | None, bool]:
    """(path of the program a process runs, that file was deleted). (None, False): the system won't say."""
    if sys.platform == "darwin":
        import ctypes
        import errno

        try:
            lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
            buf = ctypes.create_string_buffer(4096)
            ctypes.set_errno(0)
            if lib.proc_pidpath(pid, buf, len(buf)) > 0:
                path = os.fsdecode(buf.value)
                return path, not os.path.exists(path)
            return None, ctypes.get_errno() == errno.ENOENT  # the process is there, its file is not
        except (OSError, AttributeError):
            return None, False
    try:
        path = os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return None, False
    return path, path.endswith(" (deleted)")


def _blind(root: Path, sock: str) -> bool:
    """A program started in this server cannot read the workspace's folder, although this process can. Only
    a clear no counts: a server that does not answer in time is not judged."""
    from orch import runs_live

    try:
        os.listdir(root)
    except OSError:
        return False  # not the server's fault: a fresh one would not see it either
    with tempfile.TemporaryDirectory(prefix="orch-look-") as d:
        # a file, not the command line: no quoting for whichever shell tmux uses; it prints nothing, because
        # tmux could show that in a person's terminal
        script, answer = Path(d) / "look.sh", Path(d) / "answer"
        q = shlex.quote(str(root))
        script.write_text(
            f"(cd {q} && ls {q}) >/dev/null 2>&1\necho $? >{shlex.quote(str(answer))}\n", encoding="utf-8"
        )
        try:
            runs_live.tmux(
                root, "run-shell", f"/bin/sh {shlex.quote(str(script))}", server=sock, timeout=LOOK_SECONDS
            )
            return answer.read_text(encoding="utf-8").strip() not in ("", "0")
        except (OSError, subprocess.SubprocessError):
            return False


def problem(root: Path, sock: str) -> str | None:
    """What is wrong with the server behind this socket (a key of REASONS), None when it is good or not
    running. Never for orch's own terminal host on Windows."""
    if os.name == "nt":
        return None
    who = _identity(root, sock)
    if who is None:
        return None
    pid, version = who
    if not pid:
        return "replaced"
    path, gone = _program(pid)
    if gone:
        return "removed"
    if path and version:
        # its OWN file, never the tmux on PATH: a computer may have two, and both are fine
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            r = subprocess.run([path, "-V"], capture_output=True, text=True, timeout=LOOK_SECONDS)
            now = r.stdout.strip().removeprefix("tmux ")
            if r.returncode == 0 and now and now != version:
                return "replaced"
    return "blind" if _blind(root, sock) else None


def ready(root: Path) -> str:
    """Right before a new session: the server to start it in. A bad one is left to the sessions it has and
    a fresh one takes its place. Never raises: when it cannot tell, the current server is used."""
    from orch import diag, runs

    current = _load(root)[0]
    if os.name == "nt":
        return current
    try:
        why = problem(root, current)
        if why is None:
            return current
        with runs.locked(root, "terminal-server"):
            now, older = _numbers(root)
            if why == "blind" and len(older) >= MOST_BLIND:
                return current
            if _name(root, now) != current:
                return _name(root, now)  # another start moved on meanwhile
            number = 1  # the lowest free one, so names are used again and never pile up
            while number in (now, *older) or _identity(root, _name(root, number)) is not None:
                number += 1
            _save(root, number, [now, *older])
            fresh = _name(root, number)
        diag.log("run.terminal_server_moved", "warn", root=root, reason=why, old=current, new=fresh)
        tidy(root)
        return fresh
    except Exception as e:  # noqa: BLE001 - the look never stops a start
        with contextlib.suppress(Exception):
            diag.log("run.terminal_server_look_failed", "warn", root=root, why=e.__class__.__name__)
        return _load(root)[0]


def tidy(root: Path) -> None:
    """Forget the older servers that are gone (a tmux server ends with its last session)."""
    from orch import runs, runs_live

    if os.name == "nt" or not _load(root)[1]:
        return
    over = []
    for sock in _load(root)[1]:
        try:
            r = runs_live.tmux(root, "list-sessions", "-F", "#S", server=sock, timeout=LOOK_SECONDS)
            if r.returncode == 0 and not r.stdout.strip():  # told by the person's settings to stay when empty
                runs_live.tmux(root, "kill-server", server=sock, timeout=LOOK_SECONDS)
        except (OSError, subprocess.SubprocessError):
            continue  # it does not answer now: it may still hold a helper
        # any other failure (a tmux that cannot talk to it) says nothing about the helpers in it
        if _NO_SERVER.search(r.stderr or "") if r.returncode != 0 else not r.stdout.strip():
            over.append(sock)
    if over:
        with runs.locked(root, "terminal-server"):
            current, older = _numbers(root)
            _save(root, current, [n for n in older if _name(root, n) not in over])


def doctor(root: Path) -> list[tuple[bool, str]]:
    """(fine, what it is) for `orch doctor`: one line for each bad server that still runs."""
    out = []
    for sock in servers(root):
        why = problem(root, sock)
        if why:
            out.append((False, f"An old terminal server still runs: {REASONS[why]}."))
    return out
