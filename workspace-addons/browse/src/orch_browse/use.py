"""orch browse on the workspace's real browser (ORCH-4535): each command attaches to the door for its ticket, does
one step in the run's own tab and leaves. The tab stays; its number is kept in the ticket's run folder. No site list
and no read-only rule: the browser is the person's, with their logins (ORCH-4531). Linux and macOS; on Windows the
walled per-ticket browser (broker.py) answers these commands."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import paths, realbrowser, shared, takeover
from .broker import _wrap
from .snapshot import SNAPSHOT_JS

TEXT_MAX = 60_000
STEP_MS = 30_000
DOWNLOAD_SECONDS = 60
ASK_SECONDS = 30 * 60
NOT_OPEN = "No browser is open for this ticket."
START = "Start one: orch browse open <address>"


class Stop(Exception):
    """The command is not done; the helper reads this."""


def on(root: Path) -> bool:
    """Helpers use the workspace's real browser here: Linux or macOS, and no locked mode (shared.locked)."""
    return realbrowser.supported() and not shared.locked(root)


def _control(folder: Path) -> str:
    return str(paths.read_state(folder).get("control") or "helper")


def _wait_for_person(folder: Path) -> bool:
    """True after a person had the browser: the step they interrupted is not run on a page they changed."""
    if _control(folder) == "helper" or not shared.health(folder):
        return False
    print("A person is using the browser; your step waits.", file=sys.stderr, flush=True)
    deadline = time.monotonic() + takeover.WAIT_SECONDS
    while _control(folder) != "helper" and shared.health(folder):
        if time.monotonic() > deadline:
            raise Stop(takeover.STILL_HELD)
        time.sleep(1)
    return True


# ------------------------------------------------------------------ the run's own tab


def _tab_file(root: Path, tid: str) -> Path:
    return paths.run_dir(root, tid) / "tab"


def _saved(root: Path, tid: str, run: str) -> str:
    try:
        doc = json.loads(_tab_file(root, tid).read_text(encoding="utf-8"))
        return str(doc["tab"]) if doc.get("run") == run else ""
    except (OSError, ValueError, KeyError, AttributeError):
        return ""


def _keep(root: Path, tid: str, run: str, tab: str) -> None:
    paths._replace_text(_tab_file(root, tid), json.dumps({"run": run, "tab": tab}))


def _id(context, page) -> str:
    cdp = context.new_cdp_session(page)
    try:
        return cdp.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        cdp.detach()


class Tab:
    """One command's connection: the run's tab, or none yet."""

    def __init__(self, root: Path, tid: str, context):
        self.root, self.tid, self.context = root, tid, context
        self.run = os.environ.get("ORCH_RUN", "")
        self.said: list[str] = []
        saved = _saved(root, tid, self.run)
        self.page = next((p for p in context.pages if saved and _id(context, p) == saved), None)
        if self.page:
            self._listen(self.page)

    def _listen(self, page) -> None:
        def dialog(d) -> None:
            self.said.append(f"The page showed a message, now closed: {d.message[:300]}")
            d.accept() if d.type == "beforeunload" else d.dismiss()

        page.on("dialog", dialog)

    def new(self):
        self.page = self.context.new_page()
        self._listen(self.page)
        self.remember()
        return self.page

    def remember(self) -> None:
        _keep(self.root, self.tid, self.run, _id(self.context, self.page))

    def settle(self, before: list) -> None:
        """After a click or a key: a tab the page opened becomes the run's tab, then the page gets a moment."""
        from playwright.sync_api import Error as PwError

        self.page.wait_for_timeout(500)
        opened = [p for p in self.context.pages if p not in before]
        if opened:
            self.page = opened[-1]
            self._listen(self.page)
            self.remember()
        with contextlib.suppress(PwError):  # a page that never stops loading is read as it is
            self.page.wait_for_load_state("domcontentloaded", timeout=10_000)

    # -- what the helper reads

    def extras(self) -> str:
        said, self.said = self.said, []
        return "\n" + _wrap("\n".join(said)) if said else ""

    def look(self) -> str:
        r = self.page.evaluate(SNAPSHOT_JS, int(time.time() * 1000) % 1_000_000_000)
        body = "\n".join(r["lines"])[:TEXT_MAX]
        return _wrap(f"Page: {r['title']} ({r['url']})\n{body}") + self.extras()

    def element(self, ref: str):
        try:
            n = int(str(ref).strip("[]@e"))
        except ValueError:
            raise Stop(f"'{ref}' is not an element number from orch browse look") from None
        found = self.page.locator(f'[data-orch-ref$="-{n}"]')
        if found.count() == 0:
            raise Stop(f"[{n}] is not on the page any more. Run orch browse look and use the new numbers.")
        return found.first


# ------------------------------------------------------------------ the commands


def _address(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        if "://" in url:
            raise Stop("Only http:// and https:// addresses open here.")
        url = "https://" + url
    try:
        urlsplit(url).port  # noqa: B018 - a bad port raises here
    except ValueError:
        raise Stop("Not opened: that is a bad address. Check it and try again.") from None
    return url


def _upload_files(root: Path, names: list[str]) -> list[str]:
    """Files of the workspace or of the folder the helper works in, never orch's keys (shared.may_upload)."""
    folder = shared.home(root)
    inside, here = [root.resolve()], Path.cwd().resolve()
    if (
        not Path.home().resolve().is_relative_to(here)
    ):  # started in the home folder: that is not a work folder
        inside.append(here)
    out = []
    for name in names:
        f = shared.may_upload(root, folder, str(Path(name).expanduser().absolute()))
        if not any(f.is_relative_to(p) for p in inside):
            raise Stop(f"{name} is outside the workspace. Copy it into the ticket's files first.")
        out.append(str(f))
    return out


def _upload(tab: Tab, rest: list[str]) -> str:
    from playwright.sync_api import Error as PwError

    if len(rest) < 2:
        raise Stop("orch browse upload <number> <file> [<file> ...]")
    files = _upload_files(tab.root, rest[1:])
    loc = tab.element(rest[0])
    if (loc.get_attribute("type") or "").lower() == "file":
        loc.set_input_files(files, timeout=STEP_MS)
    else:
        try:
            with tab.page.expect_file_chooser(timeout=5000) as chooser:
                loc.click(timeout=10_000)
            chooser.value.set_files(files)
        except PwError:
            raise Stop(f"[{rest[0]}] did not ask for a file. Use the number of the file field.") from None
    tab.page.wait_for_timeout(500)
    return f"Gave [{rest[0]}] {len(files)} file(s). Run orch browse look to see what the page did."


def _arrived(folder: Path, tid: str, skip: int) -> list[str]:
    try:
        with open(folder / "downloads.jsonl", "rb") as f:
            f.seek(skip)
            rows = [json.loads(line) for line in f.read().splitlines()]
    except (OSError, ValueError):
        return []
    return [str(r.get("path")) for r in rows if isinstance(r, dict) and r.get("ticket") == tid]


def _download(tab: Tab, folder: Path, rest: list[str]) -> str:
    if not rest:
        raise Stop("orch browse download <number> [seconds to wait]")
    try:
        wait = min(int(rest[1]), 600) if len(rest) > 1 else DOWNLOAD_SECONDS
    except ValueError:
        raise Stop("orch browse download <number> [seconds to wait]") from None
    loc = tab.element(rest[0])
    try:
        skip = (folder / "downloads.jsonl").stat().st_size
    except OSError:
        skip = 0
    loc.click(timeout=10_000)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        got = _arrived(folder, tab.tid, skip)
        if got:
            return "\n".join(f"Downloaded: {p}" for p in got)
        tab.page.wait_for_timeout(500)  # lets the page's own events through
    return f"No file arrived in {wait} s. A later one still goes to the ticket's files."


def _step(tab: Tab, folder: Path, cmd: str, rest: list[str]) -> str:
    page = tab.page
    if cmd in ("open", "go"):
        if not rest:
            raise Stop(f"orch browse {cmd} <address>")
        url = _address(rest[0])
        from playwright.sync_api import Error as PwError

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=STEP_MS)
        except PwError as e:
            raise Stop(
                "Could not open the page. What the browser said:\n"
                + _wrap(f"{url}: {str(e).splitlines()[0][:300]}")
            ) from None
        tab.settle(list(tab.context.pages))
        if tab.page.url.startswith("chrome-error:"):  # the browser's own error page is not the page
            raise Stop(f"The page did not open: the browser shows an error page.\n{_wrap(url)}")
        return tab.look()
    if cmd == "look":
        return tab.look()
    if cmd == "read":
        text = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
        return _wrap(f"Page: {page.title()} ({page.url})\n{text[:TEXT_MAX]}") + tab.extras()
    if cmd == "back":
        page.go_back(wait_until="domcontentloaded", timeout=STEP_MS)
        tab.settle(list(tab.context.pages))
        return tab.look()
    if cmd == "shot":
        dest = paths.shots_dir(tab.root, tab.tid) / f"page-{time.strftime('%H%M%S')}.png"
        page.screenshot(path=str(dest), full_page=False, timeout=STEP_MS)
        return f"Picture saved: {dest}" + tab.extras()
    if cmd == "status":
        return f"The browser is open ({len(tab.context.pages)} tab(s)).\n" + _wrap(
            f"Page: {page.title()} ({page.url})"
        )
    if cmd == "upload":
        return _upload(tab, rest) + tab.extras()
    if cmd == "download":
        return _download(tab, folder, rest) + tab.extras()
    before = list(tab.context.pages)
    if cmd == "click":
        if not rest:
            raise Stop("orch browse click <number>")
        tab.element(rest[0]).click(timeout=10_000)
    elif cmd in ("type", "fill"):
        if len(rest) < 2:
            raise Stop(f"orch browse {cmd} <number> <text>")
        tab.element(rest[0]).fill(" ".join(rest[1:]), timeout=10_000)
        return f"Filled [{rest[0]}]." + tab.extras()
    elif cmd == "select":
        if len(rest) < 2:
            raise Stop("orch browse select <number> <option>")
        tab.element(rest[0]).select_option(" ".join(rest[1:]), timeout=10_000)
    elif cmd == "press":
        if not rest or not rest[0].replace("+", "").isalnum():
            raise Stop("orch browse press <key>, for example Enter or PageDown")
        page.keyboard.press(rest[0])
    else:
        raise Stop(f"Unknown command {cmd!r}. Run orch browse --help.")
    tab.settle(before)
    return tab.look()


@contextlib.contextmanager
def _attached(root: Path, tid: str):
    from playwright.sync_api import Error as PwError
    from playwright.sync_api import sync_playwright

    run = os.environ.get("ORCH_RUN", "")
    doc = shared.attach(root, tid, run, via="cli", of_run=True)
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(doc["endpoint"], timeout=90_000)
        except PwError as e:  # it did not start: its own reason, not "Unexpected status 503" (ORCH-6751)
            st = shared.status(root)
            if st["browser"] != "open" and st.get("why"):
                raise Stop(st["why"]) from e
            raise
        try:
            yield Tab(root, tid, browser.contexts[0])
        finally:
            browser.close()  # ends this connection; the tabs stay


def _ask(root: Path, tid: str, folder: Path, why: str) -> str:
    """A person takes control in the dashboard (a sign-in, a robot check) and gives back. The helper waits."""
    if not why.strip():
        raise Stop('orch browse ask-person "<why>"')
    run = os.environ.get("ORCH_RUN", "")
    with _attached(root, tid) as tab:
        if tab.page is None:
            raise Stop(f"{NOT_OPEN} Open the page the person is needed on first: orch browse open <address>")
        if realbrowser.mac():  # nothing to take over in the dashboard there: the window is on their screen
            # only the site's name goes into the question: the rest of an address is the site's own text
            site = urlsplit(tab.page.url).hostname or "the site"
            return (
                "On a Mac the person uses the browser window itself, and nothing here waits for them. Ask on the "
                f'ticket (orch ask): "In a new tab of the browser in your Dock (Chrome for Testing), go to {site}: '
                f'{why.strip()[:300]}" Then open the page again with orch browse open.'
            )
        tab.page.bring_to_front()  # what the person sees first
    mine = folder / "asks" / f"{tid}.json"
    mine.parent.mkdir(mode=0o700, exist_ok=True)
    paths._replace_text(
        mine, json.dumps({"why": why.strip()[:300], "tab": _saved(root, tid, run), "pid": os.getpid()})
    )
    print("Waiting for a person to take over the browser (up to 30 minutes)…", file=sys.stderr, flush=True)
    since = 0.0
    deadline = time.monotonic() + ASK_SECONDS
    try:
        while time.monotonic() < deadline or since:
            if not shared.health(folder):
                raise Stop("The browser stopped while waiting. Start again: orch browse open <address>")
            if _control(folder) != "helper":
                since = since or time.time()
                if time.monotonic() > deadline + takeover.WAIT_SECONDS:
                    raise Stop(takeover.STILL_HELD)
            elif since:
                until = time.strftime("%H:%M")
                began = time.strftime("%H:%M", time.localtime(since))
                return (
                    f"A person used the browser from {began} to {until}; nothing typed was kept by orch. "
                    "Run orch browse look."
                )
            time.sleep(1)
    finally:
        mine.unlink(missing_ok=True)
    return "Nobody took over. Ask on the ticket with orch ask, or go on without it."


def command(root: Path, tid: str, cmd: str, rest: list[str]) -> tuple[int, str]:
    from playwright.sync_api import Error as PwError

    try:
        folder = shared.home(root)
        run = os.environ.get("ORCH_RUN", "")
        if cmd in ("status", "close") and not (shared.health(folder) and _saved(root, tid, run)):
            return 0, NOT_OPEN
        if cmd not in ("open", "go", "close", "status") and not _saved(root, tid, run):
            return 2, f"{NOT_OPEN} {START}"
        if _wait_for_person(folder):
            return 0, takeover.LOOK_AGAIN
        if cmd == "ask-person":
            return 0, _ask(root, tid, folder, " ".join(rest))
        with _attached(root, tid) as tab:
            if cmd == "close":
                if tab.page:
                    tab.page.close()
                _tab_file(root, tid).unlink(missing_ok=True)
                shared.drop_keys(folder, tid, run, via="cli")
                return 0, "Closed your tab. The browser keeps its logins."
            if tab.page is None:
                if cmd not in ("open", "go"):
                    return 2, f"{NOT_OPEN} {START}"
                tab.new()
            return 0, _step(tab, folder, cmd, rest)
    except Stop as e:
        return 2, str(e)
    except (shared.Refused, realbrowser.NoBrowser) as e:
        return 2, str(e)
    except PwError as e:
        return 2, "The browser refused that step:\n" + _wrap(str(e).splitlines()[0][:300])
