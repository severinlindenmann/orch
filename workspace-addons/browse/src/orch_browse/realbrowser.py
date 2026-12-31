"""One real Chromium for the whole workspace (ORCH-4534, concept ORCH-4531 option A): its folder, its screen, how it
starts and how it ends. Linux and macOS.

- Started as a plain program, never by Playwright: automation switches, `--remote-debugging-port=0` and a debugging
  pipe all make a site see an automated browser and refuse it (spike ORCH-4533). orch picks a free port on 127.0.0.1;
  only the door (door.py) knows it.
- Its folder is in the person's own orch folder, never in the workspace: `<orch home>/browse/<workspace id>/` (0700),
  so a synced or copied workspace carries no sign-in.
- On Linux it draws on a screen of its own (Xvfb: a free display number it picks itself, no network, its own access
  cookie). On a Mac it is a window on the person's screen: it starts with none, and the door opens it minimised, the
  one way that leaves the person's own program in front (spike ORCH-4533).
- `--restore-last-session` keeps logins that have no end date (session cookies) over a close and a crash.
- It is always asked to close first; a kill can lose the last half minute of cookies.
"""

from __future__ import annotations

import contextlib
import json
import os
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


class NoBrowser(Exception):
    """The browser cannot start here; the text says what to do."""


def mac() -> bool:
    """The browser is a window on the person's own screen here."""
    return sys.platform == "darwin"


def supported() -> bool:
    return sys.platform == "linux" or mac()


def child_env(**more: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ENV_KEEP or k.startswith("LC_")}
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
    if mac():  # only the downloaded browser was tested there, and never the person's own Chrome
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
            program = (
                "chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
                if mac()
                else "chrome-linux*/chrome"
            )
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


def _processes() -> list[tuple[int, bytes]]:
    """(pid, command line) of this user's processes."""
    out = []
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
    if mac():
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


def _alive(pid: int) -> bool:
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
    """Ask first (Chromium writes its cookies on SIGTERM), then kill."""
    for sig, seconds in ((signal.SIGTERM, wait), (signal.SIGKILL, 5)):
        for pid in pids:
            with contextlib.suppress(OSError):
                os.kill(pid, sig)
        deadline = time.monotonic() + seconds
        while (pids := [p for p in pids if _alive(p)]) and time.monotonic() < deadline:
            time.sleep(0.1)
        if not pids:
            return


# ------------------------------------------------------------------ the browser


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
        return self.proc is not None and not self.display and not mac()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def clear_leftovers(self) -> None:
        """An earlier run that was killed may have left its browser and screen running: end them, politely first.
        Only when no browser uses the profile any more are its own locks removed."""
        profile_arg = f"--user-data-dir={self.profile}"
        _end(_procs_with(profile_arg, skip=" --type="), CLOSE_SECONDS)
        _end(_procs_with(profile_arg), 2)
        _end(_procs_with(str(self.xauth)), 2)
        for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            (self.profile / name).unlink(missing_ok=True)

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
        if mac() or not shutil.which("Xvfb"):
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
        if mac():  # any window at start takes the front from the person's program (spike ORCH-4533)
            return [*out, "--no-startup-window"]
        if not self.display:
            out.append("--headless=new")  # no screen: the last resort, some sites refuse it
        return [*out, "about:blank"]

    def start(self, proxy_port: int, log: Path, program: str | None = None) -> None:
        if not supported():
            raise NoBrowser("The real browser works on Linux and macOS. Use orch browse open here.")
        if os.getuid() == 0:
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
        """End it (SIGTERM first, which still writes the cookies) and its screen."""
        if self.proc is not None:
            if self.proc.poll() is None:
                _end([self.proc.pid], CLOSE_SECONDS)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(5)
        self.proc, self.port, self.ws_url = None, 0, ""
        self._stop_screen()
