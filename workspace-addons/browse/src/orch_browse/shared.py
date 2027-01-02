"""The process that looks after the workspace's one real browser, and the commands around it (ORCH-4534).

`serve` holds the folder's lock, runs the network filter and the door, starts the browser when the first helper
attaches, starts it again after a crash, and closes it politely after 30 minutes without a command. With the
Services add-on on it is a service of the workspace (it is in `orch services list`); else a process of its own.

Everything lives in `<orch home>/browse/<workspace id>/` (0700):
  profile/       the browser's own folder: every sign-in (as sensitive as a password)
  keys.json      one line per key: its sha256, the ticket, when it was last used. The key itself is never stored
  b.sock         the live view of its screen (screen.py), for this user only; on Windows view.json, the name and
                 key of the named pipe that stands in for it
  state.json     {pid, port, state, browser, screen, view, tickets, control, why}: what runs, never a key or the
                 private debugging port
  locked.json    {"locked": true} while a person has locked mode on: this browser does not run (ORCH-4538)
  opened.jsonl   {t, ticket, host} for each site a ticket opened, and {t, host, why} for what was blocked
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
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
from urllib.parse import urlsplit

from . import hold, netcheck, paths, realbrowser, screen, screencast, signins
from .door import Refuse
from .proxy import OpenFilter

IDLE_SECONDS = 30 * 60
KEY_SECONDS = 24 * 3600  # a run that was killed never gives its key back: a key nobody used for a day ends
LOG_MAX = 5_000_000
NAT64_SECONDS = 60  # how often the network's own IPv6 prefixes are read again while the browser runs
NAT64_WAIT = 5  # a start waits this long for them; a slower answer counts when it comes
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


# ------------------------------------------------------------------ locked mode

LOCKED = (
    "Locked mode is on, so the shared browser is off. Use orch browse open <address>: a fresh browser for the "
    "ticket that only reads the listed sites."
)


def locked(root: Path) -> bool:
    """A person has locked mode on (ORCH-4538): each ticket gets the walled browser (broker.py), and this one does
    not run. The switch lies next to the logins, not in the workspace, so a changed workspace file never unlocks.
    A file that cannot be read counts as on."""
    try:
        folder = home(root)
    except Refused:  # no folder of its own, so no shared browser either
        return False
    return _locked_in(folder)


def _locked_in(folder: Path) -> bool:
    try:
        return json.loads((folder / "locked.json").read_text(encoding="utf-8"))["locked"] is not False
    except FileNotFoundError:
        return False
    except (OSError, ValueError, KeyError, TypeError):
        return True


def set_locked(root: Path, on: bool) -> None:
    """Turn locked mode on or off; the caller checked that a person asks. On returns only when
    the shared browser has ended; its keys end too, its logins stay."""
    folder = home(root)
    paths._replace_text(folder / "locked.json", json.dumps({"locked": on}))
    if on and realbrowser.supported():
        with _keys(folder) as keys:  # first, so none is left when the rest fails; new_key gives no new one
            keys.clear()
        with paths.start_lock(folder) as got:  # a start under way ends first; a later one reads the switch
            if not got:
                raise Refused(STILL_CLOSING)
            if not stop(root):  # no answer from it: it may still be starting or ending
                _wait_ended(folder)


# ------------------------------------------------------------------ uploads


def _within(f: Path, folder: Path) -> bool:
    """The file lies in that folder, however it is spelled: a Mac's disk takes `.ORCH/Secrets` for `.orch/secrets`,
    so the folders themselves are compared, not only their names."""
    if f.is_relative_to(folder):
        return True
    for parent in f.parents:
        with contextlib.suppress(OSError):
            if os.path.samefile(parent, folder):
                return True
    return False


def may_upload(root: Path, folder: Path, name: str) -> Path:
    """The file as it may go to a site: never orch's keys or anything of the person's orch folder (every
    workspace's logins live there), however the path is written. A full path only: this process and the one
    that asks may stand in different folders."""
    if not Path(name).is_absolute():
        raise Refused(f"{name} is not a full path.")
    f = Path(name).resolve()
    private = [(root / ".orch" / "secrets").resolve(), folder.parent.parent.resolve()]
    if any(_within(f, p) for p in private):
        raise Refused(f"{name} holds keys or logins and is never uploaded.")
    if not f.is_file():  # a whole folder could hold them
        raise Refused(f"{name} is not a file.")
    return f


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


def new_key(folder: Path, ticket: str, run: str = "", via: str = "", of_run: bool = False) -> str:
    """via: a way in that keeps one key per run (the browser tools, orch browse): its older one goes. of_run: the
    run is orch's own, so the key ends with it."""
    key = secrets.token_urlsafe(32)
    with _keys(folder) as keys:
        if _locked_in(folder):  # turned on since the caller looked
            raise Refused(LOCKED)
        if via:
            for h, k in list(keys.items()):
                if (k["ticket"], k.get("run"), k.get("via")) == (ticket, run, via):
                    del keys[h]
        keys[_hash(key)] = {
            "ticket": ticket,
            "run": run,
            "used": int(time.time()),
            **({"via": via} if via else {}),
            **({"of_run": True} if of_run and run else {}),
        }
    return key


def drop_keys(folder: Path, ticket: str, run: str = "", via: str = "") -> int:
    """End the ticket's keys (only this run's, or this way in, when named). Its tabs close when it has none left."""
    with _keys(folder) as keys:
        gone = [
            h
            for h, k in keys.items()
            if k["ticket"] == ticket and (not run or k.get("run") == run) and (not via or k.get("via") == via)
        ]
        for h in gone:
            del keys[h]
    return len(gone)


def _run_over(root: Path, ticket: str, run: str) -> bool:
    """The ticket's record of this run has its end (`runs`, history.md). Cannot tell: it is not over."""
    try:
        from orch import tickets

        rows = tickets.load(root, ticket).get("runs")
        return any(isinstance(r, dict) and r.get("id") == run and bool(r.get("ended")) for r in rows or [])
    except Exception:  # noqa: BLE001 - no core, or a ticket that cannot be read
        return False


def end_over(root: Path, folder: Path, live: set[str]) -> None:
    """End the keys of runs that are over, so their tabs close. A ticket with a program still connected keeps
    its own: a live helper's tab is never closed."""
    over = [
        h
        for h, k in read_keys(folder).items()
        if k.get("of_run") and k["ticket"] not in live and _run_over(root, k["ticket"], str(k.get("run")))
    ]
    if over:
        with contextlib.suppress(Refused), _keys(folder) as keys:
            for h in over:
                keys.pop(h, None)


# ------------------------------------------------------------------ downloads and questions

NAME_BAD = re.compile(r"[^\w .()+,=@-]")


def free_name(where: Path, suggested: str) -> Path:
    """A plain file name in `where` that no file has yet. The site chose it: never the name of a file helpers
    read as their instructions, so that check comes after all cleaning."""
    name = (
        NAME_BAD.sub("_", Path(suggested.replace("\\", "/")).name).strip(" .")[-120:].strip(" .")
        or "download"
    )
    try:
        from orch import tickets

        name = tickets.outside_name(name)
    except ImportError:  # no core to ask (the add-on's own tests): no name is trusted
        name = f"received-{name}"
    stem, suffix = Path(name).stem, Path(name).suffix
    dest, n = where / name, 1
    while dest.exists() or dest.is_symlink():
        n += 1
        dest = where / f"{stem}-{n}{suffix}"
    return dest


def keep_download(root: Path, folder: Path, ticket: str, got: Path, name: str, url: str) -> Path:
    """A finished download goes to the ticket's files; one of the person's (no ticket) stays in the browser's
    folder."""
    where = root / ".orch" / "tickets" / ticket / "artifacts" if ticket else folder / "downloads"
    where.mkdir(parents=True, exist_ok=True)
    dest = free_name(where, name)
    shutil.move(got, dest)
    os.chmod(dest, 0o600)
    if ticket:
        row = {"t": round(time.time(), 3), "ticket": ticket, "path": str(dest)}
        fd = os.open(folder / "downloads.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        host = urlsplit(url).hostname or "a page"
        hold.ticket_line(root, ticket, f"Downloaded {dest.name} from {host} into the ticket's files.")
    return dest


def asks(folder: Path) -> dict[str, dict]:
    """{ticket: {"why", "tab"}}: the helpers that wait for a person at the shared browser. A command that was
    killed leaves its file behind: it counts only while its process runs."""
    out = {}
    for f in (folder / "asks").glob("*.json"):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
            if not realbrowser.alive(int(doc["pid"])):
                continue
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            continue
        out[f.stem] = {"why": str(doc.get("why") or "")[:300], "tab": str(doc.get("tab") or "")}
    return out


# ------------------------------------------------------------------ signed-in sites


def delete_profile(browser: realbrowser.Browser) -> None:
    """Every sign-in goes: the browser's own folder and the list of what was opened. The caller holds the folder's
    lock and the browser is closed."""
    browser.clear_leftovers()  # nothing may still write into it
    try:
        shutil.rmtree(browser.profile)
    except FileNotFoundError:
        pass
    except OSError as e:
        raise Refused(f"Not every sign-in could be deleted ({e.strerror}). Try again.") from None
    (browser.folder / signins.VISITED).unlink(missing_ok=True)


def signed_in(root: Path) -> list[str]:
    folder = home(root)
    if health(folder):
        return screen.ask_signins(root, "signins")["sites"]
    return signins.from_file(folder)


def forget(root: Path, site: str) -> list[str]:
    if locked(root):  # only the running browser can take one site out of its folder
        raise Refused(
            "Locked mode is on, so the shared browser is off and cannot forget one site. Forget all of them, or turn "
            "locked mode off first."
        )
    ensure(root)
    return screen.ask_signins(root, "forget", site)["sites"]


def forget_all(root: Path) -> None:
    folder = home(root)
    if not health(folder):
        lock = paths.broker_lock(folder)  # no process may start on the folder meanwhile
        if lock is not None:
            try:
                delete_profile(realbrowser.Browser(folder))
                return
            finally:
                os.close(lock)
        if locked(root):  # it is on its way out
            raise Refused(STILL_CLOSING)
        ensure(root)  # one is starting: it does it
    screen.ask_signins(root, "forget-all")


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
        self.nat64_read: asyncio.Task | None = None
        self.nat64_at = 0.0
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
            self.key_ticket,
            self.ensure_browser,
            self.opened,
            self.used,
            {"workspace": folder.name},
            room=self.make_room,
            uploadable=lambda name: may_upload(root, folder, name),
            downloads=folder / "incoming",
            downloaded=lambda t, got, name, url: keep_download(root, folder, t, got, name, url),
            own_window=realbrowser.own_window(),
            visited=self.visited,
        )
        self.origins = dict.fromkeys(signins.visited(folder))  # in the order they were first opened
        self.blocked = False  # files and settings pages were tried in the browser that runs, and do not open
        self.hold = hold.Hold(self.door, lambda t, text: hold.ticket_line(root, t, text), self.state)
        self.hold.asked = lambda t: asks(folder).get(t, {}).get("tab", "")
        self.views = screen.Views(
            folder,
            self.shown,
            functools.partial(screencast.show, self.door),
            hold=self.hold,
            stop=self._stopped_by_person,
            signins=self.about_signins,
            quit=self.stopping.set,
        )
        self.said: tuple = ()

    # -- what the live view asks

    def shown(self) -> None:
        """Why there is no live view now (screen.NoView), else nothing."""
        if self.stopping.is_set() or not self.browser.running() or not self.gone or self.gone.done():
            raise screen.NoView("No browser is open.")
        if not realbrowser.own_window() and not self.browser.display:
            raise screen.NoView("The browser has no screen here (Xvfb is missing). A person installs xvfb.")
        if not self.blocked:
            raise screen.NoView(
                "This Chromium does not keep its file and settings pages closed, so the live view stays off. "
                "Update Chromium, then try again."
            )

    def _view(self) -> bool:
        try:
            self.shown()
        except screen.NoView:
            return False
        return True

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

    async def read_nat64(self) -> None:
        """The network's own IPv6 spelling of IPv4 addresses, so a metadata address cannot hide in it. Read again
        before each browser start and while it runs: the network changes under a process that lives for days
        (ORCH-6478, #6116). A lookup that failed keeps the prefixes known so far."""
        self.nat64_at = time.monotonic()
        got = await asyncio.to_thread(netcheck.read_nat64)
        if got is not None:
            self.filter.nat64 = got

    def nat64_again(self) -> asyncio.Task:
        """One lookup at a time, beside the rounds: a slow name server never holds them up."""
        if self.nat64_read is None or self.nat64_read.done():
            self.nat64_read = asyncio.create_task(self.read_nat64())
        return self.nat64_read

    async def ensure_browser(self) -> str:
        """The browser's private address; starts it when it does not run."""
        async with self.starting:
            if self.stopping.is_set():
                raise Refused("The browser is closing. Try again in a minute.")
            if locked(self.root):
                raise Refused(LOCKED)
            if self.browser.running() and self.gone and not self.gone.done():
                return self.browser.ws_url
            await self._after_end()
            await asyncio.wait({self.nat64_again()}, timeout=NAT64_WAIT)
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

    def visited(self, url: str) -> None:
        o = signins.origin(url)
        if o and o not in self.origins:
            self.origins[o] = None
            with contextlib.suppress(OSError):
                signins.write_visited(self.folder, list(self.origins))

    async def about_signins(self, asked: dict) -> dict:
        """The Browser page's list, and Forget: the running browser does it itself."""
        try:
            if asked["do"] == "forget-all":
                await self.forget_all()
            elif asked["do"] == "forget":
                await self.forget(asked["site"])
            return {"ok": True, "sites": await self.signed_in()}
        except (Refused, Refuse, realbrowser.NoBrowser) as e:
            return {"ok": False, "why": str(e)[:1000]}
        except Exception as e:  # noqa: BLE001 - the person hears that it did not work, never a half answer
            print(f"{time.strftime('%FT%T')} signed-in sites: {type(e).__name__}: {e}", flush=True)
            what = (
                "That did not work." if asked["do"] != "signins" else "The signed-in sites could not be read."
            )
            return {"ok": False, "why": f"{what} Try again."}

    async def signed_in(self) -> list[str]:
        async with self.starting:  # never while it starts or closes
            if not (self.browser.running() and self.gone and not self.gone.done()):
                return await asyncio.to_thread(signins.from_file, self.folder)
            cookies = await self.door.cookies()
        return signins.sites([(c["domain"], c["httpOnly"]) for c in cookies], list(self.origins))

    async def forget(self, name: str) -> None:
        site = signins.site_of(name)
        if not site:
            raise Refused("Which site?")
        await self.ensure_browser()  # only the browser itself can take one site's sign-in out of its folder
        self.used()
        async with self.starting:
            if not self.browser.running():  # it closed in the moment between
                raise Refused("The browser just closed. Try again.")
            theirs = [o for o in self.origins if signins.site_of(urlsplit(o).hostname or "") == site]
            async with self.hold.busy:  # nobody takes control halfway
                # no helper opens the site again while it is forgotten; with a person in control they are out already
                helpers = self.hold.state == "helper"
                try:
                    if helpers:
                        await self.door.shut()
                    await self.door.forget(site, theirs)
                finally:
                    if helpers:
                        self.door.release()
            for o in theirs:
                self.origins.pop(o, None)
            with contextlib.suppress(OSError):  # the sign-in is gone either way
                signins.write_visited(self.folder, list(self.origins))

    async def forget_all(self) -> None:
        async with self.starting:  # nothing starts the browser while its folder goes
            await self._close_now("a person forgot every sign-in")
            await asyncio.to_thread(delete_profile, self.browser)
            self.origins = {}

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
            await self._close_now(why)

    async def _close_now(self, why: str) -> None:
        """The caller holds `starting`."""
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

    async def make_room(self) -> None:
        """Ended runs' tabs close now, not at the next round."""
        await asyncio.to_thread(end_over, self.root, self.folder, {c.ticket for c in self.door.clients})
        self._load_keys()
        await self.door.drop({k["ticket"] for k in self.keys.values()})

    async def tick(self, n: int) -> None:
        if locked(self.root):  # the switch stops it itself; this is for a switch that was cut off half way
            self.stopping.set()
            return
        if n % 5 == 0:
            await asyncio.to_thread(end_over, self.root, self.folder, {c.ticket for c in self.door.clients})
        self._load_keys()
        if n % 60 == 0:
            self._age_keys()
            self._load_keys()
            if not self._still_on():
                self.stopping.set()
                return
        await self.door.drop({k["ticket"] for k in self.keys.values()})
        await self.hold.tick()
        # a person's control, also while their page is away (paused): closing then would end it mid sign-in
        if self.hold.state != "helper" or asks(self.folder):
            self.used()
        if self.said != self._said():
            self.state()
        if self.browser.proc is not None and time.monotonic() - self.nat64_at > NAT64_SECONDS:
            self.nat64_again()
        quiet = time.monotonic() - self.used_at
        if self.browser.proc is not None and not self.browser.running():
            async with self.starting:
                if not self.browser.running():
                    await self._after_end()
                    self.state(why="the browser stopped by itself; it starts again on the next use")
        elif self.browser.proc is not None and quiet > self.idle and not realbrowser.own_window():
            # on a Mac or Windows a person uses the window itself, which orch does not see: it never closes under
            # their hands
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
            # Windows' event loop takes no handler; a stop from outside is asked (stop())
            if realbrowser.windows():
                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(self.stopping.set))
            else:
                loop.add_signal_handler(sig, self.stopping.set)
        await asyncio.to_thread(self.browser.clear_leftovers)
        await self.read_nat64()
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
ENDED_SECONDS = 40
STILL_CLOSING = "The browser is still closing. Look again in a minute: orch browse real status"


def serve(root: Path, service: bool = False) -> int:
    if not realbrowser.supported():
        print("The real browser works on Linux, macOS and Windows.")
        return 2
    if locked(root):
        print(LOCKED)
        return 0  # not a failure: the service tool does not start it again
    os.umask(0o077)  # every file here is the person's alone
    folder = home(root)
    lock = paths.broker_lock(folder)
    if lock is None:  # one per folder, also for two copies of a workspace with the same id
        print("The workspace's browser is already looked after by another process.")
        return BUSY
    if locked(root):  # turned on between the look above and the lock
        os.close(lock)
        return 0
    try:
        asyncio.run(Server(root, folder, service).run())
    finally:
        os.close(lock)
    return 0


# ------------------------------------------------------------------ start, stop, attach


def health(folder: Path) -> int | None:
    """The door's port when this workspace's door answers there."""
    st = paths.read_state(folder)
    port = st.get("port")
    if not isinstance(port, int) or port <= 0 or st.get("state") == "ended":  # Windows takes 2 s to refuse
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
            **(
                {"creationflags": 0x00000200 | 0x08000000}  # new process group, no window
                if realbrowser.windows()
                else {"start_new_session": True}
            ),
        )


def ensure(root: Path) -> int:
    """The door's port; starts the process that looks after the browser when it does not run."""
    if not realbrowser.supported():
        raise Refused("The real browser works on Linux, macOS and Windows. Use orch browse open here.")
    if locked(root):
        raise Refused(LOCKED)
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
        if locked(root):  # turned on while this start waited
            raise Refused(LOCKED)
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


def attach(root: Path, ticket: str, run: str = "", via: str = "", of_run: bool = False) -> dict:
    """What a helper's run needs to use the browser. Its key is shown once and stored nowhere."""
    if run and not RUN_NAME.fullmatch(run):
        raise Refused("That is not a run's name.")
    port = ensure(root)
    key = new_key(home(root), ticket, run, via, of_run)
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
    asked = False
    if realbrowser.windows():
        # a stop from outside ends a Windows process and its browser at once, and their newest sign-ins with them:
        # ask it to close the browser and end by itself first
        with contextlib.suppress(Refused):
            screen.ask(root, "quit")
            _wait_ended(folder)
            asked = True
    if not (_is_service(root) and _services(root, "stop", SERVICE, "--json") is not None) and not asked:
        pid = paths.read_state(folder).get("pid")
        words = realbrowser.command_words(
            pid
        )  # only one still ours: a pid can belong to another program by now
        if words is not None:  # None: it just ended by itself
            if not {"real", "serve"} <= words:
                raise Refused("The browser's process could not be found. Restart the computer to end it.")
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
    _wait_ended(folder)
    return True


def _wait_ended(folder: Path) -> None:
    deadline = time.monotonic() + ENDED_SECONDS
    while time.monotonic() < deadline:
        lock = paths.broker_lock(folder)
        if lock is not None:
            os.close(lock)
            return
        time.sleep(0.2)
    raise Refused(STILL_CLOSING)


MCP_PACKAGE = "@playwright/mcp@0.0.88"  # pinned; an update is its own pull request


def _no_tools() -> int:
    """The browser tools' server in locked mode: it answers and has no tool, so no helper's tool list shows a broken
    server."""
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            n, method, params = msg["id"], msg["method"], msg.get("params") or {}
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # a notification, or nothing to answer
        out: dict = {"jsonrpc": "2.0", "id": n}
        if method == "initialize":
            out["result"] = {
                "protocolVersion": params.get("protocolVersion") or "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "orch-browser", "version": "1"},
                "instructions": LOCKED,
            }
        elif method in ("tools/list", "ping"):
            out["result"] = {"tools": []} if method == "tools/list" else {}
        else:
            out["error"] = {"code": -32601, "message": LOCKED}
        print(json.dumps(out), flush=True)
    return 0


def mcp(root: Path, ticket: str) -> int:
    """The browser tools of one helper run: Playwright's MCP server, attached to the door for this ticket. orch's
    MCP door starts it (manifest [mcp_server]). The key goes in its environment, never on a command line."""
    if locked(root):
        return _no_tools()
    # Windows looks for a program in the current folder first, where a helper writes: there program_argv finds it below
    npx = None if realbrowser.windows() else shutil.which("npx")
    if not npx and not realbrowser.windows():
        print("npx is not installed, so there are no browser tools.", file=sys.stderr)
        return 2
    run = os.environ.get("ORCH_RUN", "")
    # It reads a file to upload itself and sends the browser the bytes, so the door never sees the path. Its own rule
    # holds instead: only files in the folder it starts in and in its output folder (links resolved), so it starts
    # in the ticket's files. Its tool that runs any code would get past that: blocked in the manifest.
    files = root / ".orch" / "tickets" / ticket / "artifacts"
    pictures = paths.shots_dir(root, ticket)
    for d in (files, pictures):
        d.mkdir(parents=True, exist_ok=True)
        if d.resolve() != root.resolve() / d.relative_to(root):  # a link would open another folder to uploads
            print(f"{d} is a link, so there are no browser tools.", file=sys.stderr)
            return 2
    doc = attach(root, ticket, run, via="mcp", of_run=True)
    env = {
        k: v for k, v in os.environ.items() if not k.upper().startswith("PLAYWRIGHT_")
    }  # none widens the rule
    env |= {
        # Windows looks for a program in the current folder first, and helpers write into that one
        "NoDefaultCurrentDirectoryInExePath": "1",
        "PLAYWRIGHT_MCP_CDP_ENDPOINT": doc["endpoint"],
        "PLAYWRIGHT_MCP_OUTPUT_DIR": str(pictures.resolve()),
        "PLAYWRIGHT_MCP_IGNORE_ROOTS": "true",
        "PLAYWRIGHT_MCP_FILE_PATHS": "absolute",  # the helper stands in another folder
    }
    # --prefix: npx looks for the package and its settings (.npmrc, node_modules) in the browser's private folder,
    # never in the folder the helper works in, which could name another program
    where = home(root) / "tools"
    where.mkdir(mode=0o700, exist_ok=True)
    args = ["--prefix", str(where), "-y", MCP_PACKAGE]
    if realbrowser.windows():
        from orch import mcpdoor_up

        try:  # from the full folders of the PATH only, and no argument that its .cmd launcher would read as a command
            argv = mcpdoor_up.program_argv("npx", args, files, env)
        except mcpdoor_up.Refused as e:
            print(f"There are no browser tools: {e}", file=sys.stderr)
            return 2
        # exec there starts a second program and ends this one: the tools' pipe would close
        return subprocess.run(argv, env=env, cwd=files, check=False).returncode
    os.chdir(files)
    os.execve(npx, [npx, *args], env)


def command(root: Path, rest: list[str], ticket, run: str, as_json: bool) -> tuple[int, str]:
    """`orch browse real start|stop|status|attach|detach|serve`. ticket() names the ticket or refuses."""
    what = rest[0] if rest else "status"
    if what == "mcp":
        return mcp(root, ticket()), ""
    if what == "serve":
        return serve(root, "--service" in rest[1:]), ""
    if what == "start":
        ensure(root)
    if what in ("start", "status"):
        st = status(root)
        if as_json:
            return 0, json.dumps(st)
        if locked(root):
            return 0, LOCKED
        if not st["running"]:
            return 0, "The workspace's browser does not run." + (
                f" Last time: {st['why'].rstrip('.')}." if st.get("why") else ""
            )
        if st["browser"] != "open" and st.get(
            "why"
        ):  # ready, and yet it can't open a page: say what stops it
            return 0, f"The workspace's browser is closed. Last time: {st['why'].rstrip('.')}."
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
