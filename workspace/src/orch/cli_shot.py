"""`orch shot`: screenshots of a page or file at one or more widths, with a browser that never touches the
keychain. Helpers use this instead of writing their own script, so no "Chromium Safe Storage" password
window appears on the person's screen."""

from __future__ import annotations

import base64
import contextlib
import glob
import json
import os
import queue
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from orch import chromium_sandbox
from orch.errors import Refused

# The two options that keep the macOS keychain (and its password window) out of it, plus a clean headless run.
SAFE_FLAGS = (
    "--headless=new",
    "--use-mock-keychain",
    "--password-store=basic",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-gpu",
    "--hide-scrollbars",
)
DEFAULT_WIDTHS = (1280, 1920, 390)
QUIET_SEC = 0.7  # no new network event for this long = the page has settled
_APPS = "/Applications"  # macOS apps folder (a test points it at a temp folder)
# In order of preference. Any Chromium-based browser takes the same headless flags and keychain options.
_CANDIDATES = (
    "{apps}/Google Chrome.app/Contents/MacOS/Google Chrome",
    "{apps}/Chromium.app/Contents/MacOS/Chromium",
    # Playwright's own browser: newer builds ship Chrome for Testing, older ones Chromium.app (newest first)
    "~/Library/Caches/ms-playwright/chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/"
    "Google Chrome for Testing",
    "~/Library/Caches/ms-playwright/chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
    "~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",
    "{apps}/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "{apps}/Brave Browser.app/Contents/MacOS/Brave Browser",
)
# Windows: Chrome first, then Edge (every Windows 11 has it), each under Program Files, Program Files (x86)
# and the person's own LocalAppData (a per-user install).
_WIN_ROOTS = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
_WIN_APPS = (
    ("Google", "Chrome", "Application", "chrome.exe"),
    ("Microsoft", "Edge", "Application", "msedge.exe"),
    ("Chromium", "Application", "chrome.exe"),
)


def _windows_candidates() -> list[str]:
    roots = [os.environ.get(r) for r in _WIN_ROOTS]
    found = [os.path.join(root, *app) for app in _WIN_APPS for root in roots if root]
    if local := os.environ.get("LOCALAPPDATA"):
        found.append(os.path.join(local, "ms-playwright", "chromium-*", "chrome-win*", "chrome.exe"))
    return found


_ON_PATH = ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser")


def _build(path: str) -> int:
    """Playwright's build number in .../chromium-1248/..., so the newest install is tried first."""
    m = re.search(r"[\\/]chromium-(\d+)[\\/]", path)
    return int(m.group(1)) if m else 0


def add_parsers(sub, common) -> None:
    x = sub.add_parser(
        "shot", parents=[common], help="screenshots of a page or file, with no keychain window"
    )
    x.add_argument("target", help="an address (http://...) or an HTML file")
    x.add_argument("--width", default=",".join(map(str, DEFAULT_WIDTHS)), metavar="W[,W...]")
    x.add_argument("--height", type=int, metavar="PX", help="default 800 (1080 at 1920, 844 under 500 wide)")
    x.add_argument(
        "--scale", default="1", metavar="N", help="picture pixels per page pixel, 1 to 4 (print pages)"
    )
    x.add_argument("--out", default=".", metavar="FOLDER", help="folder for the pictures")
    x.add_argument("--name", default="shot", help="start of each file name")
    x.add_argument("--wait", type=int, default=8, metavar="SEC", help="longest wait for the page to settle")
    x.add_argument(
        "--page",
        metavar="NAME[=PART][,...]",
        help="several pages of one site or HTML file in one run, after its # (e.g. home,tickets,"
        "ticket=ticket/DM1-2, or one Review card: review?card=<card id>); files are named "
        "<name>-<page>-<width>.png",
    )


def find_browser() -> str:
    env = os.environ.get("ORCH_SHOT_BROWSER")
    if env and os.access(env, os.X_OK):
        return env
    windows = os.name == "nt"
    for c in _windows_candidates() if windows else _CANDIDATES:
        found = glob.glob(c if windows else os.path.expanduser(c.format(apps=_APPS)))
        for p in sorted(found, key=lambda x: (-_build(x), x)):
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    if windows:
        # No PATH search here: on Windows it looks in the current folder first, so a chrome.exe inside a
        # downloaded project would be started. Chrome and Edge install into the folders above.
        raise Refused("No Chrome or Edge found. Set ORCH_SHOT_BROWSER to its path.")
    for n in _ON_PATH:
        if w := shutil.which(n):
            return w
    raise Refused("No Chrome, Chromium, Edge or Brave found. Set ORCH_SHOT_BROWSER to its path.")


def parse_widths(text: str) -> list[int]:
    try:
        w = [int(p) for p in text.split(",") if p.strip()]
    except ValueError:
        raise Refused(f"'{text}' is not a list of widths like 1280,390.") from None
    if not w or any(not 200 <= n <= 4000 for n in w):
        raise Refused("Widths must be between 200 and 4000.")
    return w


def parse_scale(text: str) -> float:
    try:
        n = float(text)
    except ValueError:
        n = 0.0
    if not 1 <= n <= 4:  # also refuses "nan"
        raise Refused("The scale must be a number from 1 to 4, like 2 or 3.125.")
    return n


def target_url(target: str) -> str:
    if target.startswith(("http://", "https://", "file://")):
        return target
    p = Path(target).expanduser()
    if not p.is_file():
        if "://" in target:
            raise Refused(
                f"No such file: {_no_token(target)}. Pass only the address (it starts with http://)."
            )
        raise Refused(f"No such file: {target}")
    return p.resolve().as_uri()


def _no_token(text: str) -> str:
    """The text with every sign-in token (#launch=...) cut out: a token is never printed."""
    return re.sub(r"#launch=\S*", "", text)


def command(browser: str, profile: str, width: int, height: int) -> list[str]:
    """The browser start: keychain-safe, driven over a pipe (fd 3 in, fd 4 out; on Windows two inherited
    handles named by --remote-debugging-io-pipes, added by _launch), no page yet."""
    return [
        browser,
        *SAFE_FLAGS,
        f"--user-data-dir={profile}",
        f"--window-size={width},{height}",
        "--remote-debugging-pipe",
        "about:blank",
    ]


class _Pipe:
    """The DevTools protocol over --remote-debugging-pipe: JSON messages ended by a NUL byte."""

    def __init__(self, write_fd: int, read_fd: int):
        self.w, self.r = write_fd, read_fd
        self.buf = b""
        self.next_id = 0
        self.events: list[dict] = []
        self.children: dict[str, list[str]] = {}  # session -> its frames in another process (auto-attached)
        # select() works only on sockets on Windows: there one thread reads the pipe into a queue.
        self.chunks: queue.Queue[bytes] | None = None
        if os.name == "nt":
            self.chunks = queue.Queue()
            threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.chunks is not None
        try:
            while chunk := os.read(self.r, 1 << 20):
                self.chunks.put(chunk)
        except OSError:
            pass
        self.chunks.put(b"")  # the browser closed its end

    def _chunk(self, left: float) -> bytes:
        if self.chunks is not None:
            try:
                return self.chunks.get(timeout=left)
            except queue.Empty:
                raise TimeoutError("the browser did not answer in time") from None
        if not select.select([self.r], [], [], left)[0]:
            raise TimeoutError("the browser did not answer in time")
        return os.read(self.r, 1 << 20)

    def _read(self, deadline: float) -> dict:
        while b"\0" not in self.buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("the browser did not answer in time")
            chunk = self._chunk(left)
            if not chunk:
                if self.chunks is not None:
                    self.chunks.put(b"")  # stay at the end for the next read
                raise EOFError("the browser closed by itself")
            self.buf += chunk
        msg, self.buf = self.buf.split(b"\0", 1)
        m = json.loads(msg)
        params = m.get("params") or {}
        if m.get("method") == "Target.attachedToTarget" and m.get("sessionId"):
            self.children.setdefault(m["sessionId"], []).append(params.get("sessionId"))
        elif m.get("method") == "Target.detachedFromTarget" and m.get("sessionId"):
            kids = self.children.get(m["sessionId"], [])
            if params.get("sessionId") in kids:
                kids.remove(params.get("sessionId"))
        return m

    def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 30):
        self.next_id += 1
        msg: dict = {"id": self.next_id, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        os.write(self.w, json.dumps(msg).encode() + b"\0")
        deadline = time.monotonic() + timeout
        while True:
            m = self._read(deadline)
            if m.get("id") == self.next_id:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error'].get('message')}")
                return m.get("result", {})
            if "method" in m:
                self.events.append(m)

    def wait_event(self, method: str, session: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            for i, m in enumerate(self.events):
                if m.get("method") == method and m.get("sessionId") == session:
                    del self.events[i]
                    return True
            try:
                m = self._read(deadline)
            except TimeoutError:
                return False
            if "method" in m:
                self.events.append(m)

    def settle(self, session: str, quiet: float, deadline: float) -> None:
        """Return once no network event came for `quiet` seconds, or at the deadline."""
        self.events = [m for m in self.events if m.get("sessionId") != session]
        last = time.monotonic()
        while True:
            now = time.monotonic()
            if now - last >= quiet or now >= deadline:
                return
            try:
                m = self._read(min(deadline, last + quiet))
            except TimeoutError:
                continue
            if m.get("sessionId") == session and str(m.get("method", "")).startswith("Network."):
                last = time.monotonic()


PAGE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
PAGE_PART = re.compile(r"[A-Za-z0-9/_.~-]{1,120}")
PAGE_QUERY = re.compile(r"[A-Za-z0-9/_.~%:=&+-]{1,200}")  # what a page reads after its ?: card=core%3Aq%3A...


def parse_pages(text: str | None) -> list[tuple[str, str]]:
    """--page home,ticket=ticket/DM1-2 -> [(home, home), (ticket, ticket/DM1-2)]: a file name part and what
    goes after the address's #. A page may carry a query, so one Review card can be shown alone
    (ORCH-2164): review?card=<id> -> (review, review?card=<id>), also with a name of its own
    (one=review?card=<id>)."""
    if not text:
        return []
    pages = []
    for item in (p.strip() for p in text.split(",")):
        if not item:
            continue
        head, mark, query = item.partition("?")
        name, _, part = head.partition("=")
        part = part or name
        if (
            not PAGE_NAME.fullmatch(name)
            or not PAGE_PART.fullmatch(part)
            or (mark and not PAGE_QUERY.fullmatch(query))
        ):
            raise Refused(
                f"'{item[:60]}' is not a page like home, ticket=ticket/DM1-2 or review?card=<card id>."
            )
        if any(n == name for n, _ in pages):
            raise Refused(
                f"The page name '{name}' is given twice. Name each: one={part}{mark}{query[:40]}."
                if mark
                else f"The page name '{name}' is given twice."
            )
        pages.append((name, part + mark + query))
    return pages


def page_url(url: str, part: str) -> str:
    """The site's address with the page after its #; a sign-in link (#launch=...) is spent by then."""
    return url.split("#", 1)[0] + "#" + part


STILL_LOADING = "the page was still loading"
UNANSWERED = 5  # how often in a row a frame that cannot be asked is asked again
# Busy in one frame (asked per frame by _busy below). Hidden panels do not affect the picture:
# their checks may only start when opened (ORCH-2038).
BUSY_JS = "[...document.querySelectorAll('[aria-busy=\"true\"]')].some(e => !e.closest('[hidden]'))"


def _frames(tree: dict) -> list[str]:
    ids = [((tree.get("frame") or {}).get("id"))]
    for child in tree.get("childFrames") or []:
        ids += _frames(child)
    return [i for i in ids if i]


def _busy(pipe, session: str) -> bool | None:
    """Busy anywhere: the page or any iframe in it, at any depth (add-on pages run in an iframe and set
    aria-busy there, ORCH-2021). Each frame is asked through the protocol, never through contentDocument:
    add-on iframes are sandboxed without allow-same-origin and cannot be read from the page (ORCH-2115).
    Frames in another process are their own attached sessions and are asked the same way.
    None: no frame said it is busy, but one could not be asked (ORCH-6475)."""
    sessions = [session]
    unknown = False
    for s in sessions:
        sessions += pipe.children.get(s, [])
        try:
            frames = _frames(pipe.call("Page.getFrameTree", session=s).get("frameTree") or {})
        except RuntimeError:
            unknown = True  # the frame went away meanwhile, or did not answer yet
            continue
        for frame in frames:
            try:
                ctx = pipe.call(
                    "Page.createIsolatedWorld", {"frameId": frame, "worldName": "orch-shot"}, session=s
                )
                r = pipe.call(
                    "Runtime.evaluate",
                    {"expression": BUSY_JS, "contextId": ctx["executionContextId"], "returnByValue": True},
                    session=s,
                )
            except (RuntimeError, KeyError):
                unknown = True
                continue
            if (r.get("result") or {}).get("value"):
                return True
    return None if unknown else False


def capture(pipe: _Pipe, url: str, width: int, height: int, wait: int, scale: float = 1) -> bytes:
    """One picture in a fresh tab. The viewport is set through the protocol, not the window: new
    headless Chrome never makes a window narrower than 500, so a 390 window was laid out 500 wide
    and cut at the right (ORCH-219)."""
    target = pipe.call("Target.createTarget", {"url": "about:blank"})["targetId"]
    s = pipe.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
    try:
        pipe.call("Page.enable", session=s)
        pipe.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
            session=s,
        )
        pipe.call("Network.enable", session=s)
        pipe.call(
            "Target.setAutoAttach",
            {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True},
            session=s,
        )
        failed = (pipe.call("Page.navigate", {"url": url}, session=s) or {}).get("errorText")
        if failed and failed != "net::ERR_ABORTED":  # aborted: the page sent the browser on, or a download
            raise RuntimeError(f"the page did not open: {failed.removeprefix('net::')}")
        # Wait for the load, then until the page has fetched nothing new for a moment (it renders
        # after its own requests), never longer than --wait in all.
        deadline = time.monotonic() + wait
        pipe.wait_event("Page.loadEventFired", s, wait)
        pipe.settle(s, QUIET_SEC, deadline)
        # A page that says it is still loading (aria-busy) is waited for; still busy at the end of --wait:
        # no picture, never one of a loading shape (CI pictures on a slow runner, ORCH-312).
        # A frame that could not be asked is asked again, at most UNANSWERED times in a row.
        misses = 0
        while (busy := _busy(pipe, s)) is not False:
            if time.monotonic() >= deadline:
                if busy:
                    raise TimeoutError(STILL_LOADING)
                break
            misses = misses + 1 if busy is None else 0
            if misses >= UNANSWERED:
                break
            time.sleep(0.2)
            pipe.settle(s, QUIET_SEC, min(deadline, time.monotonic() + QUIET_SEC))
        shot = pipe.call("Page.captureScreenshot", {"format": "png"}, session=s, timeout=60)
        return base64.b64decode(shot["data"])
    finally:
        try:
            pipe.call("Target.closeTarget", {"targetId": target}, timeout=10)
        except Exception:
            pass


def _height(width: int, height: int | None) -> int:
    return height or (844 if width < 500 else 1080 if width >= 1900 else 800)


def _launch_windows(cmd: list[str]) -> tuple[subprocess.Popen, _Pipe]:
    """Windows has no fds 3 and 4 for a child: hand the browser the two pipe ends as inherited handles and
    name them with --remote-debugging-io-pipes. Only these two handles are inherited (handle_list)."""
    import msvcrt

    to_browser_r, to_browser_w = os.pipe()
    from_browser_r, from_browser_w = os.pipe()
    h_in, h_out = msvcrt.get_osfhandle(to_browser_r), msvcrt.get_osfhandle(from_browser_w)
    os.set_handle_inheritable(h_in, True)
    os.set_handle_inheritable(h_out, True)
    info = subprocess.STARTUPINFO()
    info.lpAttributeList = {"handle_list": [h_in, h_out]}
    at = cmd.index("--remote-debugging-pipe") + 1
    cmd = [*cmd[:at], f"--remote-debugging-io-pipes={h_in},{h_out}", *cmd[at:]]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=info,
            close_fds=True,
        )
    except BaseException:
        _close(to_browser_w)
        _close(from_browser_r)
        raise
    finally:
        _close(to_browser_r)
        _close(from_browser_w)
    return proc, _Pipe(to_browser_w, from_browser_r)


def _launch(cmd: list[str]) -> tuple[subprocess.Popen, _Pipe]:
    if os.name == "nt":
        return _launch_windows(cmd)
    to_browser_r, to_browser_w = os.pipe()
    from_browser_r, from_browser_w = os.pipe()

    def fds():  # in the child: the browser reads commands on fd 3 and answers on fd 4
        # Copy both out of the way first: os.pipe() may itself have returned 3 or 4.
        a, b = os.dup(to_browser_r), os.dup(from_browser_w)
        os.dup2(a, 3)  # dup2 makes the new fd inherited by the browser
        os.dup2(b, 4)

    log = _error_output(cmd)
    with open(log, "wb") if log else contextlib.nullcontext(subprocess.DEVNULL) as said:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=said,
            preexec_fn=fds,
            close_fds=False,  # os.pipe() fds are not inherited; dup2 makes only 3 and 4 inherited
        )
    os.close(to_browser_r)
    os.close(from_browser_w)
    return proc, _Pipe(to_browser_w, from_browser_r)


def _error_output(cmd: list[str]) -> Path | None:
    """Where this browser's error output is kept: in its own profile, removed with it."""
    profile = next((a.partition("=")[2] for a in cmd if a.startswith("--user-data-dir=")), "")
    return Path(profile, "orch-shot-errors.log") if os.path.isdir(profile) else None


def _why_closed(cmd: list[str], proc: subprocess.Popen | None) -> str:
    """The sentence for a browser that ended by itself over its blocked sandbox (ORCH-6820), else ""."""
    log = _error_output(cmd)
    if log is None:
        return ""
    if proc is not None:
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)  # its last words are written by the time it is gone
    try:
        said = log.read_bytes()
    except OSError:
        return ""
    return chromium_sandbox.message(cmd[0]) if chromium_sandbox.SAID.encode() in said else ""


def shoot(
    target: str,
    widths: list[int],
    out_dir: Path,
    name: str,
    height: int | None,
    wait: int,
    pages: list[tuple[str, str]] | None = None,
    scale: float = 1,
) -> list[Path]:
    url = target_url(target)
    browser = find_browser()
    out_dir.mkdir(parents=True, exist_ok=True)
    # One profile and one browser for the whole run (a sign-in link in the address is spent once; the
    # cookie it sets then carries the later widths); the profile is removed by its exact path at the end.
    profile = tempfile.mkdtemp(prefix="orch-shot-")
    done: list[Path] = []
    proc = None
    pipe = None
    try:
        cmd = command(browser, profile, max(widths), _height(max(widths), height))
        proc, pipe = _launch(cmd)
        if pages and "#launch=" in url:  # sign in once; the cookie carries every page after it
            try:
                capture(pipe, url, widths[0], _height(widths[0], height), wait, scale)
            except (TimeoutError, EOFError, OSError, RuntimeError, KeyError, ValueError) as e:
                if why := _why_closed(cmd, proc):
                    raise Refused(f"No picture was made. {why}") from None
                raise Refused(f"The sign-in link did not open ({e}).") from None
        shown = _no_token(url)
        for pname, part in pages or [("", "")]:
            for w in widths:
                stem = f"{name}-{pname}-{w}" if pname else f"{name}-{w}"
                out = (out_dir / f"{stem}.png").resolve()
                if pname:
                    page = page_url(url, part)
                else:
                    page = url if not done else shown
                where = page_url(shown, part) if pname else shown
                try:
                    try:
                        data = capture(pipe, page, w, _height(w, height), wait, scale)
                    except (TimeoutError, EOFError, BrokenPipeError) as e:
                        # A loaded machine can leave a browser stuck (a call unanswered, CI, ORCH-796) or
                        # end it mid-picture (a Windows VM, ORCH-4176). A stuck browser stays stuck, so a
                        # retry in it failed too (ORCH-4260): try that picture once more in a fresh browser.
                        # Never for a page still loading, never with a sign-in link, never while the old
                        # browser still holds the profile. A run signed in by a link tries once more in the
                        # same browser: a fresh one may lack the sign-in cookie (a killed one never saved it).
                        if str(e) == STILL_LOADING or "#launch=" in page:
                            raise
                        if "#launch=" in url:
                            if not isinstance(e, TimeoutError):
                                raise
                        else:
                            gone = _stop(proc, pipe)
                            proc = pipe = None
                            if not gone:
                                raise
                            proc, pipe = _launch(cmd)
                        data = capture(pipe, page, w, _height(w, height), wait, scale)
                except (TimeoutError, EOFError, OSError, RuntimeError, KeyError, ValueError) as e:
                    if why := _why_closed(cmd, proc):
                        raise Refused(f"No picture was made for {where} at {w} wide. {why}") from None
                    hint = ""
                    if str(e) == STILL_LOADING and "#launch=" not in url and url.startswith("http"):
                        hint = " If it waits for a sign-in, pass a link made in Settings > Sign-in."
                    elif isinstance(e, (EOFError, BrokenPipeError)):
                        hint = f" Open {browser} once yourself to see why, or install Google Chrome."
                    raise Refused(f"No picture was made for {where} at {w} wide ({e}).{hint}") from None
                if not data:
                    raise Refused(f"No picture was made for {where} at {w} wide.")
                out.write_bytes(data)
                done.append(out)
    finally:
        _stop(proc, pipe)
        _remove_profile(profile)
    return done


def _stop(proc: subprocess.Popen | None, pipe: _Pipe | None) -> bool:
    """Close the browser this run started and its pipe. True once it is gone."""
    if pipe is not None:
        try:
            pipe.call("Browser.close", timeout=10)
        except Exception:
            pass
        _close(pipe.w)
    gone = proc is None or _end(proc)
    # The read end only after the browser is gone: on Windows a close waits for the reader thread's read
    # (a browser that outlives its kill keeps that end; the thread ends with this command).
    if pipe is not None and (gone or os.name != "nt"):
        _close(pipe.r)
    return gone


def _end(proc: subprocess.Popen) -> bool:
    """Wait for the browser this run started to end; kill it when it does not. True once it is gone.
    A browser slow to go never fails the command: the pictures are made by then (a loaded Windows machine
    took over 20 s to end Edge after its kill, ORCH-2206)."""
    try:
        proc.wait(timeout=15)
        return True
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.kill()  # only the browser this run started
        proc.wait(timeout=30)
        return True
    except (subprocess.TimeoutExpired, OSError):
        return False


def _close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


def _remove_profile(profile: str) -> None:
    """Remove the run's own profile. On Windows the browser's helpers can hold a file a moment after it
    closed, so try a few times before leaving it to the system's temp cleanup."""
    for _ in range(10):
        shutil.rmtree(profile, ignore_errors=True)
        if not os.path.exists(profile) or os.name != "nt":
            return
        time.sleep(0.3)


def dispatch(args, root: Path) -> bool:
    if args.cmd != "shot":
        return False
    files = shoot(
        args.target,
        parse_widths(args.width),
        Path(args.out),
        args.name,
        args.height,
        args.wait,
        parse_pages(getattr(args, "page", None)),
        parse_scale(args.scale),
    )
    if getattr(args, "json", False):
        print(json.dumps({"files": [str(f) for f in files]}))
    else:
        print("\n".join(str(f) for f in files))
    return True
