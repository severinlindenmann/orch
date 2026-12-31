"""After `orch update` replaced this package, a running server restarts itself on the next page request.

The server compares a cheap stamp of its installed files (version, content hash of server.py and the page, and
orch's and this add-on's list of installed files with their hashes, so a change in any file counts: ORCH-4727) with
the one taken at start (cached for 2 s). The content, not the inode or time: turning on another
add-on reinstalls orch's shared tool env and writes the same files again, which is no update (ORCH-2744). When it changed, the page request is answered with a short
"orch is restarting" page that reloads itself, and the process is replaced by a fresh one (same pid,
same port, same nonce) once the new code imports. POSIX only (on Windows exec starts a new pid, so `orch update`
restarts the service instead). Own copy per add-on."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

_run = subprocess.run  # tests patch this name, never the global subprocess.run (other threads use that)

PKG = "orch_" + Path(__file__).resolve().parent.name.removeprefix("orch_")
_HERE = Path(__file__).resolve().parent
_TTL = 2.0
_SETTLE, _SETTLE_MOST = 0.25, 3.0  # seconds between two looks that must agree, and the longest wait for that
_lock = threading.Lock()
_cache: dict = {"at": -1e9, "stamp": None}
_state: dict = {"restarting": False, "failed": None, "thread": None}

MARK = "data-orch-restarting"
# Asks until the dashboard itself answers, then loads it. A refresh does not do that (ORCH-6527): on an address with a
# #place Chrome only jumps inside the page, and one that comes while the server is away ends on an error page.
SCRIPT = (
    "const again=()=>setTimeout(async()=>{try{const r=await fetch('/',{cache:'no-store'});"
    "if(r.ok&&!(await r.text()).includes('"
    + MARK
    + "'))return location.reload()}catch{}again()},1000);again()"
)
# The page when the kit has no restarting.html (an older core)
PLAIN = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>orch is restarting</title></head>'
    "<body><p>orch is restarting. This page comes back by itself.</p></body></html>"
)
_LOOK = {  # what restarting.html uses of the kit's sheets: the lines that start like this (None: the whole sheet)
    "tokens.css": None,
    "components.css": ("*{box-sizing", "body{", ".brand{", ".brand img,.brand-mark{"),
    "widgets.css": (
        ".door{",
        "@keyframes door-in{",
        ".door-inner{",
        ".door-title{",
        ".door-text{",
        "@media(max-width:600px){.door-title{",
        "@media(prefers-reduced-motion:reduce){.door{",
    ),
}
_SHEET = re.compile(r'<link rel="stylesheet" href="[a-z.]+">\n?')


def _sha(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


def _restarting() -> tuple[bytes, str]:
    """The restarting page (kit: restarting.html) and its CSP. One piece, look and script inside: a file it asked for
    would be cut off by the restart. Made at the start, since an update replaces the kit's files."""
    page, look = PLAIN, ""
    try:
        import orch_ui

        kit = Path(orch_ui.__file__).resolve().parent / "static"
        found = (kit / "restarting.html").read_text(encoding="utf-8")
        for name, starts in _LOOK.items():
            sheet = (kit / name).read_text(encoding="utf-8")
            look += (
                sheet
                if starts is None
                else "\n".join(x for x in sheet.splitlines() if x.startswith(starts)) + "\n"
            )
        page = _SHEET.sub("", found)
    except (ImportError, OSError, TypeError, ValueError):
        look = ""
    page = page.replace("<html ", f"<html {MARK} ", 1)
    if look:
        page = page.replace("</head>", f"<style>{look}</style></head>", 1)
    page = page.replace("</body>", f"<script>{SCRIPT}</script></body>", 1)
    csp = f"default-src 'none'; connect-src 'self'; script-src {_sha(SCRIPT)}; "
    csp += f"style-src {_sha(look)}; " if look else ""
    return page.encode(), csp + "frame-ancestors 'self'; base-uri 'none'"


PAGE, PAGE_CSP = _restarting()


def _sig(p: Path):
    try:
        data = p.read_bytes()
    except OSError:
        return None
    return (len(data), hashlib.sha256(data).hexdigest())


def _version() -> str | None:
    try:
        from importlib.metadata import version

        return version(PKG.replace("_", "-"))
    except Exception:  # noqa: BLE001 - not installed as a distribution (a source checkout)
        return None


def _code_id() -> str | None:
    """The installed code of orch and this add-on."""
    try:
        from orch import addons

        return addons.code_id(("orch-workspace", PKG.replace("_", "-")))
    except Exception:  # noqa: BLE001 - no orch to ask (or an older one): the other parts still tell
        return None


_code: dict = {}  # the last known answer of each part of the stamp


def stamp() -> tuple:
    """What is installed now. While an install is being written (`orch addon add` writes the same files again) each
    part is missing for a moment: then its last answer still counts, so a half-written install is no update. It was
    one, and the open page reloaded in the middle of the add: its window with the steps was gone (ORCH-6457)."""
    now = {
        "version": _version(),
        "server": _sig(_HERE / "server.py"),
        "page": _sig(_HERE / "web" / "index.html"),
        "id": _code_id(),
    }
    _code.update({k: v for k, v in now.items() if v is not None})
    return tuple(_code.get(k) for k in now)


_START = stamp()


def _settled() -> tuple:
    """The stamp once two looks agree. A file list that is just being written reads as another install for some
    milliseconds (ORCH-6457). Nothing to wait for while the stamp is the one this process started with."""
    got = stamp()
    for _ in range(int(_SETTLE_MOST / _SETTLE)):
        if got == _START:
            break
        time.sleep(_SETTLE)
        was, got = got, stamp()
        if got == was:
            break
    return got


def changed(now: float | None = None) -> bool:
    """True when the installed files are no longer the ones this process started with (cheap, cached)."""
    t = time.monotonic() if now is None else now
    with _lock:
        if t - _cache["at"] >= _TTL:
            _cache.update(at=t, stamp=_settled())
        return _cache["stamp"] != _START


def _children() -> list[int]:
    """The pids of this process's children, ended or still running."""
    try:
        ps = subprocess.Popen(
            ["ps", "-A", "-o", "pid=,ppid="],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return []
    with ps:
        out = ps.stdout.read()
    me = os.getpid()
    rows = [line.split() for line in out.splitlines()]
    return [int(r[0]) for r in rows if len(r) == 2 and int(r[1]) == me and int(r[0]) != ps.pid]


def _collect(pids: list[int]) -> list[int]:
    """Wait, without blocking, for each of these; the ones still running are returned."""
    left = []
    for pid in pids:
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == 0:
                left.append(pid)
        except ChildProcessError:
            pass
    return left


def reap_inherited() -> None:
    """A restart in place keeps the pid, so what the old image started is still a child of this one, and nothing
    here would ever wait for it: each stayed a zombie (ORCH-6799). Call before this process starts anything:
    every child there is now is one of those. Only they are waited for, never `waitpid(-1)`, which would take the
    exit code of a command this process runs itself."""
    if os.name == "nt":
        return
    left = _collect(_children())
    if not left:
        return

    def run():
        pids = left
        while pids:
            time.sleep(1.0)
            pids = _collect(pids)

    threading.Thread(target=run, daemon=True, name="reap").start()


def new_argv(orig: list[str], port: int) -> list[str] | None:
    """The command of the new process, rebuilt (not copied): this interpreter with -P (the working folder is never
    on the import path), `-m <package>`, the old arguments after the module name with the same port (no
    auto-port, no ready file: the starter is gone). None when this process was not started as `-m <package>`."""
    try:
        i = orig.index("-m")
    except ValueError:
        return None
    if orig[i + 1 : i + 2] != [PKG]:
        return None
    out, skip = [], False
    for a in orig[i + 2 :]:
        if skip:
            skip = False
        elif a in ("--ready-file", "--port"):
            skip = True
        elif a.startswith(("--ready-file=", "--port=")) or a == "--auto-port":
            continue
        else:
            out.append(a)
    return [sys.executable, "-P", "-m", PKG, *out, "--port", str(port)]


def _runs_new_code() -> bool:
    """The same isolation as the exec: -P, the package's parent folder as cwd, the same environment."""
    try:
        r = _run(
            [sys.executable, "-P", "-c", f"import {PKG}.server"],
            capture_output=True,
            check=False,
            timeout=30,
            stdin=subprocess.DEVNULL,
            cwd=_HERE.parent,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def restart(port: int, root: Path | None = None, delay: float = 0.3) -> bool:
    """Schedule the exec of a fresh process (once). False when not possible here (Windows, not started as
    `-m <package>`, already restarting, or this very install already failed its import check)."""
    argv = getattr(sys, "orig_argv", None)
    new = new_argv(argv, port) if argv else None
    if os.name == "nt" or not new:
        return False
    if root is not None:  # as the service start passes it (#377): ORCH_ROOT names this workspace, resolved
        os.environ["ORCH_ROOT"] = str(Path(root).resolve())
    with _lock:  # check-and-set is one step: concurrent requests start one restart
        now = stamp()
        if _state["restarting"] or now == _state["failed"]:
            return False
        _state["restarting"] = True

    def run():
        time.sleep(delay)  # the answer is on the wire
        failed = True
        if _runs_new_code():
            cwd = os.getcwd()
            try:
                os.chdir(_HERE.parent)  # never exec from the workspace folder
                os.execv(sys.executable, new)
            except OSError:
                with contextlib.suppress(OSError):
                    os.chdir(cwd)
        with _lock:  # the new build does not run: serve the normal page until the files change again
            _state["failed"] = now if failed else None
            _state["restarting"] = False

    t = threading.Thread(target=run, daemon=True, name="selfupdate")
    _state["thread"] = t
    t.start()
    return True


UPDATED_HEADER = "X-Orch-Updated"  # on a 503 for a data request: the page reloads (ORCH-3967)
# E2E r12 #27: a page's own repeating read (Home's live sessions every 3 s) says so with this header. It gets the same
# answer with 200: the browser logs every 503 as an error in the console, even one the page handles.
POLL_HEADER = "X-Orch-Poll"


def answer_data(handler) -> bool:
    """At the top of a data request (/api/...): when the install changed, the page that asks is the new one
    and this process still runs the old code (ORCH-3967: an old server gave new page code its old state, and
    Settings > Add-ons stayed empty). Answer 503 with UPDATED_HEADER and restart; the page reloads and gets the
    'restarting' page. False (answered normally) when no restart is possible here, as before."""
    if not changed():
        return False
    port = getattr(handler.server, "page_port", None) or handler.server.server_address[1]
    if not (restart(port, getattr(handler, "root", None)) or _state["restarting"]):
        return False
    body = b'{"error": "orch was updated; the dashboard restarts", "updated": true}'
    headers = getattr(handler, "headers", None)
    poll = headers is not None and headers.get(POLL_HEADER) == "1"
    handler._send(200 if poll else 503, body, "application/json", {UPDATED_HEADER: "1", "Retry-After": "2"})
    return True


def answer(handler) -> bool:
    """At the top of a page request: when the install changed, send the 'restarting' page and restart.
    True = answered (the caller returns)."""
    if not changed():
        return False
    port = getattr(handler.server, "page_port", None) or handler.server.server_address[1]  # the loopback port
    # a second request while the restart is under way (another tab, a reload) gets the same page
    if not (restart(port, getattr(handler, "root", None)) or _state["restarting"]):
        return False
    handler._send(200, PAGE, "text/html; charset=utf-8", csp=PAGE_CSP)
    return True
