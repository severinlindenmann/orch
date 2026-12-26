"""The process that looks after the workspace's one real browser, and the commands around it (ORCH-4534).

`serve` holds the folder's lock, runs the network filter and the door, starts the browser when the first helper
attaches, starts it again after a crash, and closes it politely after 30 minutes without a command. With the
Services add-on on it is a service of the workspace (it is in `orch services list`); else a process of its own.

Everything lives in `<orch home>/browse/<workspace id>/` (0700):
  profile/       the browser's own folder: every sign-in (as sensitive as a password)
  keys.json      one line per key: its sha256, the ticket, when it was last used. The key itself is never stored
  b.sock         the live view of its screen (screen.py), for this user only
  state.json     {pid, port, state, browser, screen, view, tickets, control, why}: what runs, never a key or the
                 private debugging port
  opened.jsonl   {t, ticket, host} for each site a ticket opened, and {t, host, why} for what was blocked
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import hold, netcheck, paths, realbrowser, screen
from .proxy import OpenFilter

IDLE_SECONDS = 30 * 60
KEY_SECONDS = 24 * 3600  # a run that was killed never gives its key back: a key nobody used for a day ends
LOG_MAX = 5_000_000
SERVICE = "browser"
RUN_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,80}")


class Refused(Exception):
    pass


def home(root: Path) -> Path:
    """The workspace's browser folder in the person's own orch folder."""
    try:
        from orch import addons

        base, wid = addons.home(root), addons.workspace_id(root)
    except ImportError:  # the add-on's own tests run without the core
        env = os.environ.get("ORCH_HOME")
        if not env:
            raise Refused("orch is not installed here.") from None
        base = Path(env)
        with contextlib.suppress(OSError):
            wid = (root / ".orch" / ".local-id").read_text(encoding="utf-8").strip()
    if not wid or not re.fullmatch(r"[0-9a-zA-Z_-]{8,64}", wid):
        raise Refused("This workspace has no id yet. Turn the add-on on again: orch addon add browse")
    for p in (base / "browse", base / "browse" / wid):
        p.mkdir(parents=True, exist_ok=True)
        os.chmod(p, 0o700)
    return base / "browse" / wid


# ------------------------------------------------------------------ keys


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _parse_keys(folder: Path) -> dict[str, dict] | None:
    """{sha256: {"ticket", "run", "used"}}; no file is no key; None: the file cannot be read."""
    try:
        doc = json.loads((folder / "keys.json").read_text(encoding="utf-8"))
        return {
            str(h): k
            for h, k in doc["keys"].items()
            if isinstance(k, dict) and isinstance(k.get("ticket"), str)
        }
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None


def read_keys(folder: Path) -> dict[str, dict]:
    return _parse_keys(folder) or {}


@contextlib.contextmanager
def _keys(folder: Path):
    """Change the keys, one change at a time."""
    fd = os.open(folder / "keys.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + 10
        while not paths._try_lock(fd):
            if time.monotonic() > deadline:
                raise Refused("The browser's keys are being changed right now. Try again.")
            time.sleep(0.05)
        keys = read_keys(folder)
        before = json.dumps(keys, sort_keys=True)
        yield keys
        if json.dumps(keys, sort_keys=True) != before:
            paths._replace_text(folder / "keys.json", json.dumps({"keys": keys}))  # 0600: mkstemp makes it so
    finally:
        os.close(fd)


def new_key(folder: Path, ticket: str, run: str = "") -> str:
    key = secrets.token_urlsafe(32)
    with _keys(folder) as keys:
        keys[_hash(key)] = {"ticket": ticket, "run": run, "used": int(time.time())}
    return key


def drop_keys(folder: Path, ticket: str, run: str = "") -> int:
    """End the ticket's keys (only this run's when it is named). Its tabs close when it has none left."""
    with _keys(folder) as keys:
        gone = [h for h, k in keys.items() if k["ticket"] == ticket and (not run or k.get("run") == run)]
        for h in gone:
            del keys[h]
    return len(gone)


# ------------------------------------------------------------------ the process


class Server:
    def __init__(self, root: Path, folder: Path, service: bool):
        self.root, self.folder, self.service = root, folder, service
        self.idle = int(os.environ.get("ORCH_BROWSE_SHARED_IDLE_SECONDS") or IDLE_SECONDS)
        self.browser = realbrowser.Browser(folder)
        self.used_at = time.monotonic()
        self.keys: dict[str, dict] = {}
        self.keys_mark: tuple | None = None
        self.touched: set[str] = set()
        self.starting = asyncio.Lock()
        self.gone: asyncio.Task | None = None
        self.stopping = asyncio.Event()
        self.why = ""
        self.log = folder / "opened.jsonl"
        with contextlib.suppress(OSError):
            if self.log.stat().st_size > LOG_MAX:
                os.replace(self.log, self.log.with_suffix(".old.jsonl"))
        self.filter = OpenFilter(lambda: {self.browser.port, self.door.port} - {0}, self.log)
        from .door import Door

        self.door = Door(
            self.key_ticket, self.ensure_browser, self.opened, self.used, {"workspace": folder.name}
        )
        self.blocked = False  # files and settings pages were tried in the browser that runs, and do not open
        self.hold = hold.Hold(self.door, lambda t, text: hold.ticket_line(root, t, text), self.state)
        self.views = screen.Views(folder, self.shown, hold=self.hold, stop=self._stopped_by_person)
        self.said: tuple = ()

    # -- what the live view asks

    def shown(self) -> tuple[str, Path]:
        """The screen to show, or why there is none."""
        if self.stopping.is_set() or not self.browser.running() or not self.gone or self.gone.done():
            raise screen.NoView("No browser is open.")
        if not self.browser.display:
            raise screen.NoView("The browser has no screen here (Xvfb is missing). A person installs xvfb.")
        if not self.blocked:
            raise screen.NoView(
                "This Chromium does not keep its file and settings pages closed, so the live view stays off. "
                "Update Chromium, then try again."
            )
        return self.browser.display, self.browser.xauth

    def _view(self) -> bool:
        try:
            self.shown()
        except screen.NoView:
            return False
        return bool(self.views.program())

    # -- what the door asks

    def key_ticket(self, key: str) -> str | None:
        self._load_keys()
        h = _hash(key)
        k = self.keys.get(h)
        if not k:
            return None
        self.touched.add(h)
        return k["ticket"]

    def used(self) -> None:
        self.used_at = time.monotonic()

    def opened(self, ticket: str, host: str) -> None:
        with contextlib.suppress(OSError):
            fd = os.open(self.log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": round(time.time(), 3), "ticket": ticket, "host": host}) + "\n")

    async def ensure_browser(self) -> str:
        """The browser's private address; starts it when it does not run."""
        async with self.starting:
            if self.stopping.is_set():
                raise Refused("The browser is closing. Try again in a minute.")
            if self.browser.running() and self.gone and not self.gone.done():
                return self.browser.ws_url
            await self._after_end()
            try:
                await asyncio.to_thread(self.browser.start, self.filter.port, self.folder / "browser.log")
                self.gone = await self.door.follow(self.browser.ws_url)
                self.blocked = await self.door.pages_blocked()
            except realbrowser.NoBrowser as e:
                self.state(why=str(e))
                raise
            except Exception:
                await asyncio.to_thread(self.browser.stop)
                raise
            self.used()
            self.state()
            return self.browser.ws_url

    async def _stopped_by_person(self) -> None:
        await self.close_browser("a person stopped it; it starts again when a helper needs it")

    async def _after_end(self) -> None:
        self.blocked = False
        await self.views.end_all()
        self.hold.browser_ended()
        if self.gone:
            self.gone.cancel()
            await asyncio.gather(self.gone, return_exceptions=True)
            self.gone = None
        await asyncio.to_thread(self.browser.stop)

    async def close_browser(self, why: str) -> None:
        async with self.starting:
            if self.browser.proc is None:
                return
            await self.door.close_browser()
            await asyncio.to_thread(self.browser.wait_closed)
            await self._after_end()
            self.state(why=why)

    # -- its own upkeep

    def _said(self) -> tuple[list[str], str]:
        """What the dashboard lists: the tickets with a page or a program here, and who has the browser."""
        here = {*self.door.owner.values(), *(c.ticket for c in self.door.clients)}
        if self.hold.state != "helper":  # the page that controls stays listed, with or without a tab
            here |= {self.hold.ticket, *self.door.waited} - {""}
        return sorted(here), self.hold.state

    def state(self, why: str = "", state: str = "ready") -> None:
        up = self.browser.running()
        tickets, control = self.said = self._said()
        paths.write_state(
            self.folder,
            {
                "pid": os.getpid(),
                "port": self.door.port,
                "state": state,
                "browser": "open" if up else "closed",
                "screen": self.browser.display if up else "",
                "view": self._view(),
                "tickets": tickets if up else [],
                "control": control,
                **({"headless": True} if up and self.browser.headless else {}),
                **({"why": why} if why else {}),
            },
        )

    def _load_keys(self) -> None:
        try:
            st = (self.folder / "keys.json").stat()
            mark = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            mark = (0, 0, 0)
        if mark != self.keys_mark:
            now = _parse_keys(self.folder)
            if now is not None:  # an unreadable file never takes the tabs of a helper at work
                self.keys, self.keys_mark = now, mark

    def _age_keys(self) -> None:
        """Write down which keys were used; end the ones nobody used for a day."""
        now = int(time.time())
        live = {c.ticket for c in self.door.clients}
        touched, self.touched = self.touched, set()
        with contextlib.suppress(Refused), _keys(self.folder) as keys:
            for h, k in list(keys.items()):
                if h in touched or k["ticket"] in live:
                    k["used"] = now
                elif now - int(k.get("used") or 0) > KEY_SECONDS:
                    del keys[h]

    async def tick(self, n: int) -> None:
        self._load_keys()
        if n % 60 == 0:
            self._age_keys()
            self._load_keys()
            if not self._still_on():
                self.stopping.set()
                return
        await self.door.drop({k["ticket"] for k in self.keys.values()})
        await self.hold.tick()
        if self.hold.state == "person":
            self.used()
        if self.said != self._said():
            self.state()
        quiet = time.monotonic() - self.used_at
        if self.browser.proc is not None and not self.browser.running():
            async with self.starting:
                if not self.browser.running():
                    await self._after_end()
                    self.state(why="the browser stopped by itself; it starts again on the next use")
        elif self.browser.proc is not None and quiet > self.idle:
            await self.close_browser("nobody used it for a while")
        elif not self.service and self.browser.proc is None and not self.keys and quiet > self.idle:
            self.stopping.set()  # a process of its own does not stay for nothing

    def _still_on(self) -> bool:
        """The add-on is still on in this workspace, and the workspace is still there."""
        if not (self.root / ".orch").is_dir():
            return False
        try:
            from orch import addons

            return addons.still_on(self.root, "browse")  # also while the add-on list cannot be read
        except Exception:  # noqa: BLE001 - cannot tell: stay
            return True

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stopping.set)
        await asyncio.to_thread(self.browser.clear_leftovers)
        # the network's own IPv6 spelling of IPv4 addresses, so a metadata address cannot hide in it
        self.filter.nat64 = await asyncio.to_thread(netcheck.nat64_prefixes)
        self.filter.start()
        old = paths.read_state(self.folder).get("port")
        await self.door.listen(old if isinstance(old, int) and 1024 <= old < 65536 else 0)
        await self.views.listen()
        self.state()
        n = 0
        try:
            while not self.stopping.is_set():
                n += 1
                try:
                    await self.tick(n)
                except Exception as e:  # noqa: BLE001 - one bad round never ends the browser
                    print(f"{time.strftime('%FT%T')} {type(e).__name__}: {e}", flush=True)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.stopping.wait(), 1)
        finally:
            await self.close_browser("")
            await self.hold.written()
            await self.views.stop()
            await self.door.stop()
            self.filter.stop()
            self.state(state="ended")


BUSY = 3


def serve(root: Path, service: bool = False) -> int:
    if not realbrowser.supported():
        print("The real browser works on Linux for now.")
        return 2
    os.umask(0o077)  # every file here is the person's alone
    folder = home(root)
    lock = paths.broker_lock(folder)
    if lock is None:  # one per folder, also for two copies of a workspace with the same id
        print("The workspace's browser is already looked after by another process.")
        return BUSY
    try:
        asyncio.run(Server(root, folder, service).run())
    finally:
        os.close(lock)
    return 0


# ------------------------------------------------------------------ start, stop, attach


def health(folder: Path) -> int | None:
    """The door's port when this workspace's door answers there."""
    port = paths.read_state(folder).get("port")
    if not isinstance(port, int) or port <= 0:
        return None
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct.open(f"http://127.0.0.1:{port}/health", timeout=3) as r:
            return port if json.load(r).get("workspace") == folder.name else None
    except (OSError, ValueError, AttributeError):
        return None


def _services(root: Path, *args: str) -> dict | None:
    """One `orch services` command; None when Services is off here or refused it."""
    try:
        from orch import addons

        if "services" not in addons.active(root):
            return None
    except Exception:  # noqa: BLE001 - no core, or it cannot tell
        return None
    from .broker import _orch_cmd

    try:
        r = subprocess.run(
            [*_orch_cmd(), "services", *args],
            cwd=root,
            env={**os.environ, "ORCH_ROOT": str(root)},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        doc = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return doc if isinstance(doc, dict) else None


def _is_service(root: Path) -> bool:
    doc = _services(root, "list", "--json")
    rows = doc.get("services") if doc else None
    return any(isinstance(s, dict) and s.get("id") == SERVICE for s in rows or [])


def _start_service(root: Path) -> bool:
    if _is_service(root):
        return _services(root, "start", SERVICE, "--json") is not None
    # The process itself, not `orch browse ...`: the service tool tells its main program to stop, and orch's launcher
    # would end without passing that on (the browser was then killed and lost its newest logins).
    command = [sys.executable, "-P", "-m", "orch_browse", "real", "serve", "--service"]
    add = (
        "add",
        "Browser",
        "--id",
        SERVICE,
        "--addon",
        "browse",
        "--start",
        "--closes-itself",
        "--json",
        "--",
        *command,
    )
    return _services(root, *add) is not None


def _spawn(root: Path, folder: Path) -> None:
    fd = os.open(folder / "serve.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as log:
        subprocess.Popen(
            [sys.executable, "-P", "-m", "orch_browse", "real", "serve"],
            cwd=root,
            env={**os.environ, "ORCH_ROOT": str(root)},
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )


def ensure(root: Path) -> int:
    """The door's port; starts the process that looks after the browser when it does not run."""
    if not realbrowser.supported():
        raise Refused("The real browser works on Linux for now. Use orch browse open here.")
    folder = home(root)
    port = health(folder)
    if port:
        return port
    with paths.start_lock(folder) as got:
        if not got:
            raise Refused("The browser is still starting. Try again in a minute.")
        port = health(folder)
        if port:
            return port
        if not _start_service(root):
            _spawn(root, folder)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            port = health(folder)
            if port:
                return port
            time.sleep(0.2)
    raise Refused(
        f"The browser did not start. Its log: {folder / 'serve.log'} (or: orch services log {SERVICE})"
    )


def attach(root: Path, ticket: str, run: str = "") -> dict:
    """What a helper's run needs to use the browser. Its key is shown once and stored nowhere."""
    if run and not RUN_NAME.fullmatch(run):
        raise Refused("That is not a run's name.")
    port = ensure(root)
    key = new_key(home(root), ticket, run)
    return {
        "endpoint": f"http://127.0.0.1:{port}/{key}",
        "ws": f"ws://127.0.0.1:{port}/devtools/browser/{key}",
        "ticket": ticket,
    }


def status(root: Path) -> dict:
    folder = home(root)
    st = paths.read_state(folder)
    if not health(folder):
        return {"running": False, "browser": "closed", **({"why": st["why"]} if st.get("why") else {})}
    return {
        "running": True,
        **{k: st[k] for k in ("pid", "browser", "screen", "view", "headless", "why") if st.get(k)},
    }


def stop(root: Path) -> bool:
    """Close the browser politely and end its process. False: it did not run."""
    folder = home(root)
    if not health(folder):
        return False
    if not (_is_service(root) and _services(root, "stop", SERVICE, "--json") is not None):
        pid = paths.read_state(folder).get("pid")
        try:  # only a process that is still ours: a pid can belong to another program by now
            words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            if not isinstance(pid, int) or not {b"real", b"serve"} <= set(words):
                raise Refused("The browser's process could not be found. Restart the computer to end it.")
            os.kill(pid, signal.SIGTERM)
        except (FileNotFoundError, ProcessLookupError):
            pass  # it just ended by itself
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        lock = paths.broker_lock(folder)
        if lock is not None:
            os.close(lock)
            return True
        time.sleep(0.2)
    raise Refused("The browser is still closing. Look again in a minute: orch browse real status")


def command(root: Path, rest: list[str], ticket, run: str, as_json: bool) -> tuple[int, str]:
    """`orch browse real start|stop|status|attach|detach|serve`. ticket() names the ticket or refuses."""
    what = rest[0] if rest else "status"
    if what == "serve":
        return serve(root, "--service" in rest[1:]), ""
    if what == "start":
        ensure(root)
    if what in ("start", "status"):
        st = status(root)
        if as_json:
            return 0, json.dumps(st)
        if not st["running"]:
            return 0, "The workspace's browser does not run." + (
                f" Last time: {st['why']}." if st.get("why") else ""
            )
        out = f"The workspace's browser is ready ({st['browser']})."
        if st.get("headless"):
            out += (
                " It has no screen here (Xvfb is missing), so some sites refuse it: a person installs xvfb."
            )
        return 0, out
    if what == "stop":
        was = stop(root)
        return 0, json.dumps({"stopped": was}) if as_json else "Closed." if was else "It did not run."
    if what == "attach":
        doc = attach(root, ticket(), run)
        return 0, json.dumps(doc) if as_json else doc["endpoint"]
    if what == "detach":
        n = drop_keys(home(root), ticket(), run)
        return 0, json.dumps({"ended": n}) if as_json else f"Ended {n} key{'' if n == 1 else 's'}."
    return 2, "orch browse real start|stop|status|attach|detach"
