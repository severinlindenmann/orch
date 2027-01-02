"""One real Chromium for the whole workspace (ORCH-4534, concept ORCH-4531 option A): its folder, its screen, how it
starts and how it ends. Linux, macOS and Windows.

- Started as a plain program, never by Playwright: automation switches, `--remote-debugging-port=0` and a debugging
  pipe all make a site see an automated browser and refuse it (spike ORCH-4533). orch picks a free port on 127.0.0.1;
  only the door (door.py) knows it.
- Its folder is in the person's own orch folder, never in the workspace: `<orch home>/browse/<workspace id>/` (0700),
  so a synced or copied workspace carries no sign-in.
- On Linux it draws on a screen of its own (Xvfb: a free display number it picks itself, no network, its own access
  cookie). On a Mac and on Windows it is a window on the person's screen: it starts with none, and the door opens it
  minimised, the one way that leaves the person's own program in front (spike ORCH-4533; Windows ORCH-7006).
- `--restore-last-session` keeps logins that have no end date (session cookies) over a close and a crash.
- It is always asked to close first; a kill can lose the last half minute of cookies. Windows has no such signal
  (a stop there ends a program at once), so it is asked over its own debugging port.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from . import paths

# Keychain-safe on a Mac, and no password window on a Linux desktop (scripts/check_headless_launch.py).
FLAGS = (
    "--use-mock-keychain",
    "--password-store=basic",
    "--no-first-run",
    "--no-default-browser-check",
    "--restore-last-session",
    "--hide-crash-restore-bubble",
    "--remote-debugging-address=127.0.0.1",
    # Its "https first" mode stops at a warning page nobody can answer here, so a site with only http never opened
    # (ORCH-6751). Without it https is still tried first, and http is used when there is none.
    "--disable-features=HttpsFirstBalancedModeAutoEnable",
    "--window-position=0,0",
    "--window-size=1280,800",
)
SCREEN = "1280x800x24"
# Pages that reach into this computer or change the browser (ORCH-4536 c6). They are off for a person at the live view
# too, by the browser's own settings in its own folder: a policy file needs admin rights and would also change the
# person's own Chromium. "devtools.availability" stays alone: it locks the helpers out as well.
BLOCKED = ("file://*", "chrome://*", "view-source:*", "devtools://*")
STILL_OPEN = ("chrome://newtab", "chrome://new-tab-page", "chrome://new-tab-page-third-party")
PROBE_SECONDS = 4  # the setup check gives an add-on 8 in all
START_SECONDS = 30
CLOSE_SECONDS = 10
# What the browser gets of orch's environment: never a key or a token.
ENV_KEEP = (
    "HOME",
    "PATH",
    "USER",
    "LOGNAME",
    "LANG",
    "LANGUAGE",
    "TZ",
    "TMPDIR",
    "XDG_RUNTIME_DIR",
    "XDG_DATA_DIRS",
    "DBUS_SESSION_BUS_ADDRESS",
    "FONTCONFIG_FILE",
    "FONTCONFIG_PATH",
)
# Without these a program on Windows does not find its own folders, and some do not start at all.
ENV_KEEP_WINDOWS = (
    "ALLUSERSPROFILE",
    "APPDATA",
    "COMPUTERNAME",
    "COMSPEC",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "NUMBER_OF_PROCESSORS",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "PUBLIC",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "USERDOMAIN",
    "USERNAME",
    "USERPROFILE",
    "WINDIR",
)
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: no console flashes up


class NoBrowser(Exception):
    """The browser cannot start here; the text says what to do."""


def mac() -> bool:
    """The browser is a window on the person's own screen here."""
    return sys.platform == "darwin"


def windows() -> bool:
    return sys.platform == "win32"


def own_window() -> bool:
    """It draws on the person's own screen, minimised: there is no screen of its own to start or to miss."""
    return mac() or windows()


def supported() -> bool:
    return sys.platform == "linux" or own_window()


def child_env(**more: str) -> dict[str, str]:
    # Windows: os.environ's names are upper case
    keep = (*ENV_KEEP, *ENV_KEEP_WINDOWS) if windows() else ENV_KEEP
    env = {k: v for k, v in os.environ.items() if k in keep or k.startswith("LC_")}
    return {**env, **more}


# ------------------------------------------------------------------ which browser


def _is_snap(path: str) -> bool:
    """Ubuntu's chromium is a snap (or a small script that starts one): it cannot use a folder starting with a dot."""
    real = os.path.realpath(path)
    if real.startswith("/snap/") or real == "/usr/bin/snap":
        return True
    try:
        with open(real, "rb") as f:
            head = f.read(4096)
    except OSError:
        return True
    return head.startswith(b"#!") and b"/snap/" in head


def system_browser() -> str | None:
    if own_window():  # only the downloaded browser was tested there, and never the person's own Chrome
        return None
    for name in ("chromium", "chromium-browser"):
        p = shutil.which(name)
        if p and not _is_snap(p):
            return p
    return None


def downloaded_browser() -> str | None:
    """Playwright's full Chromium (not the headless shell), when it is downloaded."""
    r = subprocess.run(
        [sys.executable, "-P", "-m", "playwright", "install", "--dry-run", "--no-shell", "chromium"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    for line in (r.stdout or "").splitlines():
        _, sep, where = line.partition("Install location:")
        folder = Path(where.strip())
        if sep and folder.name.startswith("chromium-") and (folder / "INSTALLATION_COMPLETE").is_file():
            if mac():
                program = "chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
            else:
                program = "chrome-win*/chrome.exe" if windows() else "chrome-linux*/chrome"
            return next((str(p) for p in sorted(folder.glob(program))), None)
    return None


def find_browser() -> str:
    """The system's own Chromium package when there is one (no "only for testing" bar), else the downloaded one."""
    found = system_browser() or downloaded_browser()
    if not found:
        raise NoBrowser("The real browser is not downloaded yet. A person runs once: orch browse setup")
    return found


def sandbox_blocked(program: str) -> str | None:
    """For the health check: the reason and the admin fix when this browser cannot start here (ORCH-6820). Only where
    Ubuntu's restriction is on is it started, with a throwaway profile."""
    from orch import procs

    if not procs.userns_restricted():
        return None
    with tempfile.TemporaryDirectory(prefix="orch-probe-", ignore_cleanup_errors=True) as profile:
        argv = [
            program,
            "--headless=new",
            "--use-mock-keychain",
            "--password-store=basic",
            "--no-first-run",
            f"--user-data-dir={profile}",
            "--dump-dom",
            "about:blank",
        ]
        try:
            r = subprocess.run(
                argv, capture_output=True, timeout=PROBE_SECONDS, stdin=subprocess.DEVNULL, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return None  # no answer either way: the page says it then
    said = getattr(r, "stderr", None) or b""  # no error output, no reason
    return procs.browser_sandbox_message(program) if procs.NO_SANDBOX_SAID.encode() in said else None


# ------------------------------------------------------------------ processes of an earlier run


def _ps(*args: str) -> list[str]:
    """macOS has no /proc. Its own ps, with a UTF-8 locale so that a folder with an umlaut reads as it is."""
    r = subprocess.run(
        ["/bin/ps", "-ww", *args], check=False, capture_output=True, env={"LC_ALL": "en_US.UTF-8"}, timeout=10
    )
    return os.fsdecode(r.stdout).splitlines()


# UTF-8 out, so that a folder with an umlaut reads as it is. A user sees the command lines of their own processes only.
LIST_PROCESSES = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-CimInstance Win32_Process | "
    'ForEach-Object { if ($_.CommandLine) { "$($_.ProcessId)`t$($_.CommandLine)" } }'
)


def _windows_processes() -> list[tuple[int, bytes]]:
    """Through PowerShell, part of Windows. Quotes are taken out (no path holds one), so that an argument reads the
    same however its writer quoted it."""
    root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    program = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        r = subprocess.run(
            [program, "-NoProfile", "-NonInteractive", "-Command", LIST_PROCESSES],
            check=False,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=30,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []  # a browser left from an earlier run then keeps its profile, and the start says it did not start
    out = []
    for row in r.stdout.decode("utf-8-sig", "replace").splitlines():
        pid, _, line = row.partition("\t")
        if pid.isdigit():
            out.append((int(pid), line.replace('"', "").strip().encode("utf-8")))
    return out


def _processes() -> list[tuple[int, bytes]]:
    """(pid, command line) of this user's processes."""
    out = []
    if windows():
        return _windows_processes()
    if mac():
        for row in _ps("-x", "-U", str(os.getuid()), "-o", "pid=,command="):
            pid, _, line = row.strip().partition(" ")
            if pid.isdigit():
                out.append((int(pid), os.fsencode(line.strip())))
        return out
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if p.stat().st_uid != os.getuid():
                continue
            words = (p / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        out.append((int(p.name), b" ".join(words)))
    return out


def command_words(pid: object) -> set[str] | None:
    """The words of the command of the process with that number; None when there is no such process. Linux keeps them
    apart, so an argument with a space in it stays one word; a Mac's ps only has the whole line."""
    if not isinstance(pid, int):
        return None
    if own_window():
        return next((set(os.fsdecode(line).split()) for p, line in _processes() if p == pid), None)
    try:
        return {os.fsdecode(w) for w in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")}
    except (FileNotFoundError, ProcessLookupError):
        return None


def _procs_with(word: str, skip: str = "") -> list[int]:
    """This user's processes that have exactly this word in their command line. Never a stored pid: a pid can belong
    to another program by now."""
    out = []
    for pid, args in _processes():
        # Chromium rewrites its command line with spaces, so a word may sit inside one long string
        line = b" " + args + b" "
        if b" " + os.fsencode(word) + b" " in line and not (skip and os.fsencode(skip) in line):
            out.append(pid)
    return out


def _windows_alive(pid: int) -> bool:
    """Never os.kill(pid, 0) on Windows: signal 0 is Ctrl+C there."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5  # access denied: it is there, and not ours
    try:
        code = wintypes.DWORD()
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def alive(pid: int) -> bool:
    """There is a running process with that number."""
    if windows():
        return pid > 0 and _windows_alive(pid)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _alive(pid: int) -> bool:
    if windows():
        return _windows_alive(pid)
    with contextlib.suppress(OSError, ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
    if mac():
        state = "".join(_ps("-o", "stat=", "-p", str(pid))).strip()
        return bool(state) and not state.startswith("Z")
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def _end(pids: list[int], wait: float) -> None:
    """Ask first (Chromium writes its cookies on SIGTERM), then kill. On Windows both end it at once: the caller
    asked it to close before (_ask_close)."""
    # there is no SIGKILL on Windows, and its SIGTERM already is the end
    for sig, seconds in ((signal.SIGTERM, wait), (getattr(signal, "SIGKILL", signal.SIGTERM), 5)):
        for pid in pids:
            with contextlib.suppress(OSError):
                os.kill(pid, sig)
        deadline = time.monotonic() + seconds
        while (pids := [p for p in pids if _alive(p)]) and time.monotonic() < deadline:
            time.sleep(0.1)
        if not pids:
            return


# ------------------------------------------------------------------ the browser


def _ask_close(url: str, port: int = 0) -> None:
    """The polite end over the debugging port: the browser writes its cookies and goes. With no url, the browser at
    this port of this computer is asked for it."""
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError, WebSocketException):
        if not url:
            with direct.open(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
                said = urlsplit(json.load(r)["webSocketDebuggerUrl"])
            # only ever this computer at the port asked, whatever answers there names
            url = f"ws://127.0.0.1:{port}{said.path}"
        with connect(url, proxy=None, open_timeout=3, close_timeout=1) as ws:
            ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
            ws.recv(timeout=3)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Browser:
    """The workspace's browser. `folder` is `<orch home>/browse/<workspace id>`; its owner holds the folder's lock."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.profile = folder / "profile"
        self.xauth = folder / "Xauthority"
        self.proc: subprocess.Popen | None = None
        self.screen: subprocess.Popen | None = None
        self.display = ""  # ":99", or "" without a screen
        self.port = 0
        self.ws_url = ""

    @property
    def headless(self) -> bool:
        return self.proc is not None and not self.display and not own_window()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def clear_leftovers(self) -> None:
        """An earlier run that was killed may have left its browser and screen running: end them, politely first.
        Only when no browser uses the profile any more are its own locks removed."""
        if windows() and self._profile_free():
            return  # nothing to look for, and listing the processes takes seconds
        profile_arg = f"--user-data-dir={self.profile}"
        main = _procs_with(profile_arg, skip=" --type=")
        if windows() and main:
            self._close_left(main)
            main = _procs_with(
                profile_arg, skip=" --type="
            )  # looked up again: Windows gives a number out anew soon
        _end(main, CLOSE_SECONDS)
        _end(_procs_with(profile_arg), 2)
        if not own_window():
            _end(_procs_with(str(self.xauth)), 2)
        for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            (self.profile / name).unlink(missing_ok=True)

    def _profile_free(self) -> bool:
        """Windows: a browser holds the profile's lockfile open while it runs, and it cannot be deleted then."""
        try:
            (self.profile / "lockfile").unlink(missing_ok=True)
        except OSError:
            return False
        return True

    def _close_left(self, pids: list[int]) -> None:
        """Windows: a browser of an earlier run is asked at the port its own command line names."""
        for pid, line in _processes():
            if pid in pids and (m := re.search(rb"--remote-debugging-port=(\d+)", line)):
                _ask_close("", int(m.group(1)))
        deadline = time.monotonic() + CLOSE_SECONDS
        while any(_alive(p) for p in pids) and time.monotonic() < deadline:
            time.sleep(0.1)

    def block_pages(self) -> None:
        """No files, no settings pages, no window that lists this computer's folders. Before every start: the
        browser writes these files when it closes."""
        prefs, state = self.profile / "Default" / "Preferences", self.profile / "Local State"
        for f, area, values in (
            (prefs, "policy", {"url_blocklist": list(BLOCKED), "url_allowlist": list(STILL_OPEN)}),
            (state, "select_file_dialogs", {"allowed": False}),
        ):
            f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                doc = None  # none yet, or broken: the browser would start afresh with it as well
            if not isinstance(doc, dict):
                doc = {}
            old = doc.get(area)
            doc[area] = {**(old if isinstance(old, dict) else {}), **values}
            paths._replace_text(f, json.dumps(doc))

    def _start_screen(self) -> None:
        self.display = ""
        if own_window() or not shutil.which("Xvfb"):
            return
        # an access cookie of its own: without one any user of this computer could look at the screen
        cookie, name = secrets.token_bytes(16), b"MIT-MAGIC-COOKIE-1"
        entry = struct.pack(">HHH", 0xFFFF, 0, 0) + struct.pack(">H", len(name)) + name
        self.xauth.unlink(missing_ok=True)
        fd = os.open(self.xauth, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(entry + struct.pack(">H", len(cookie)) + cookie)
        r, w = os.pipe()
        try:
            self.screen = subprocess.Popen(
                [
                    "Xvfb",
                    "-displayfd",
                    str(w),
                    "-screen",
                    "0",
                    SCREEN,
                    "-nolisten",
                    "tcp",
                    "-auth",
                    str(self.xauth),
                ],
                pass_fds=[w],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=child_env(),
            )
            os.close(w)
            w = -1
            got, deadline = b"", time.monotonic() + 10
            while not got.endswith(b"\n") and time.monotonic() < deadline:
                if select.select([r], [], [], 0.5)[0]:
                    chunk = os.read(r, 16)
                    if not chunk:
                        break
                    got += chunk
        finally:
            os.close(r)
            if w >= 0:
                os.close(w)
        if not got.strip().isdigit():
            self._stop_screen()
            raise NoBrowser(
                "The browser's own screen (Xvfb) did not start. Try again; if it stays, restart the computer."
            )
        self.display = f":{int(got)}"

    def _stop_screen(self) -> None:
        if self.screen is not None:
            self.screen.terminate()
            try:
                self.screen.wait(5)
            except subprocess.TimeoutExpired:
                self.screen.kill()
                self.screen.wait()
        self.screen = None
        self.display = ""

    def args(self, program: str, port: int, proxy_port: int) -> list[str]:
        out = [
            program,
            f"--user-data-dir={self.profile}",
            f"--remote-debugging-port={port}",
            f"--proxy-server=http://127.0.0.1:{proxy_port}",
            "--proxy-bypass-list=<-loopback>",  # this computer's own addresses go through the filter too
            *FLAGS,
        ]
        if own_window():  # any window at start takes the front from the person's program (spike ORCH-4533)
            return [*out, "--no-startup-window"]
        if not self.display:
            out.append("--headless=new")  # no screen: the last resort, some sites refuse it
        return [*out, "about:blank"]

    def start(self, proxy_port: int, log: Path, program: str | None = None) -> None:
        if not supported():
            raise NoBrowser("The real browser works on Linux, macOS and Windows. Use orch browse open here.")
        if not windows() and os.getuid() == 0:
            raise NoBrowser("The real browser does not run as root. Run orch as a normal user.")
        program = program or find_browser()
        for p in (self.folder, self.profile):
            p.mkdir(parents=True, exist_ok=True)
            os.chmod(p, 0o700)
        self.clear_leftovers()
        self.block_pages()
        try:
            self._start_screen()
            for _ in range(3):  # another program may take the port between picking it and the browser's start
                if self._try_start(program, proxy_port, log):
                    return
        except BaseException:
            self.stop()
            raise
        self.stop()
        raise NoBrowser(self._why(log, program))

    def _try_start(self, program: str, proxy_port: int, log: Path) -> bool:
        port = free_port()
        env = child_env(**({"DISPLAY": self.display, "XAUTHORITY": str(self.xauth)} if self.display else {}))
        with open(log, "wb") as out:
            os.chmod(log, 0o600)
            self.proc = subprocess.Popen(
                self.args(program, port, proxy_port),
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                env=env,
                umask=0o077,
            )
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + START_SECONDS
        while time.monotonic() < deadline and self.proc.poll() is None:
            with contextlib.suppress(OSError, ValueError, KeyError):
                with direct.open(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
                    url = json.load(r)["webSocketDebuggerUrl"]
                if self.proc.poll() is None:
                    self.port, self.ws_url = port, url
                    return True
            time.sleep(0.1)
        if self.proc.poll() is None:
            _end([self.proc.pid], 3)
        self.proc.wait()
        return False

    @staticmethod
    def _why(log: Path, program: str = "") -> str:
        try:
            text = log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if "No usable sandbox" in text:
            from orch import procs

            return (
                f"{procs.browser_sandbox_message(program).rstrip()}\nWithout admin rights, locked mode works here: "
                "orch browse locked on."
            )
        return f"The browser did not start. Its log: {log}"

    def wait_closed(self, seconds: float = CLOSE_SECONDS) -> bool:
        """After Browser.close: True once it has ended by itself."""
        if self.proc is None:
            return True
        try:
            self.proc.wait(seconds)
        except subprocess.TimeoutExpired:
            return False
        return True

    def stop(self) -> None:
        """End it (asked first, which still writes the cookies) and its screen."""
        if self.proc is not None:
            if windows() and self.proc.poll() is None and self.ws_url:
                _ask_close(self.ws_url)
                self.wait_closed()
            if self.proc.poll() is None:
                _end([self.proc.pid], CLOSE_SECONDS)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(5)
        self.proc, self.port, self.ws_url = None, 0, ""
        self._stop_screen()
