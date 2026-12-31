"""The Update button (Settings > About & updates): one detached `orch update`, what changed, and its result.
Also the automatic update (off until a person turns it on): a background thread asks orch about once a minute
(orch.autoupdate.tick) and passes it the person's clicks, so an update never starts in the middle of one."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

try:
    from orch import pagelaunch
    from orch.pagesession import start_detached
except ImportError:  # standalone use without orch: nothing runs
    pagelaunch = None
    start_detached = None


BUILDS = ("release", "development")
_RELEASE_NO = re.compile(
    r"[1-9][0-9]{0,5}(?:\.[1-9][0-9]{0,3})?"
)  # 33, or 33.1 (a fix release)  # "Go back to release N" (the card after a failed self-check)


def target_ok(to) -> bool:
    return to is None or to in BUILDS or (isinstance(to, str) and bool(_RELEASE_NO.fullmatch(to)))


def start_update(
    root: Path, orch_bin, env, session=None, start=None, to: str | None = None
) -> tuple[int, str]:
    """The person clicked Update (or Switch to release / development build: `to`): run `orch update` detached,
    the same update either way. `session` is the page session to keep open across the restart; a request
    without a page session is refused by the caller before this runs."""
    if pagelaunch is None:
        return 503, "Updating is not available in this install."
    if not target_ok(to):
        return 400, "Choose release, development build or a release number."
    if session is not None:
        pagelaunch.write_resume_cookie(root, session.server, session.cookie, session.secret)
    try:
        argv = ["update", "--to", to] if to else ["update"]
        pid = (start or start_detached)(argv, orch_bin=orch_bin, cwd=root, env=env)
    except OSError:
        return 503, "The update could not be started. Please try again."
    _record_update(root, pid)
    return 202, "Update started. This page reconnects when it is done."


RESTART_HOLD = 60  # seconds a Restart dashboard click blocks a second one (it takes about 10)


def start_restart(root: Path, orch_bin, env, session=None, start=None, now=None) -> tuple[int, str]:
    """The person clicked Restart dashboard in Settings (ORCH-3781): run `orch dashboard restart` detached (it
    stops this server, ends an old dashboard of this workspace that still holds the port, starts it again).
    The click answers first; the page waits for the new server (X-Orch-Boot). A second click within
    RESTART_HOLD seconds is refused."""
    if pagelaunch is None:
        return 503, "Restarting is not available in this install."
    from orch import runfiles

    mark = runfiles.run_dir(root, "dashboard") / "restart.json"
    now = time.time() if now is None else now
    held = runfiles.read_json(mark) or {}
    last, pid = held.get("at"), held.get("pid")
    if (
        isinstance(last, (int, float))
        and 0 <= now - last < RESTART_HOLD
        and not (runfiles.valid_pid(pid) and not runfiles.alive(pid))  # its run ended: a retry may go
    ):
        return 409, "The dashboard is already restarting."
    # the mark before the start: the restart can stop this server before the line after the start runs
    runfiles.write_json(mark, {"at": now})
    if session is not None:
        pagelaunch.write_resume_cookie(root, session.server, session.cookie, session.secret)
    try:
        pid = (start or start_detached)(["dashboard", "restart"], orch_bin=orch_bin, cwd=root, env=env)
    except OSError:
        runfiles.remove(mark)
        return 503, "The dashboard could not be restarted. Please try again."
    runfiles.write_json(mark, {"at": now, "pid": pid})
    return 202, "Restarting. This page opens again by itself."


def update_info(again: bool = False) -> dict:
    """Installed and newest version with what changed (plain words). orch keeps the answer for every workspace
    of this computer and asks its source about once a day; `again` (a person's Check again) asks now, at most
    every five minutes."""
    try:
        from orch import addons, updateinfo

        data = dict(updateinfo.check_again() if again else updateinfo.info())
        data["source"] = f"{addons.repo()} ({addons.ref()})"[:200]
        data["ref"] = addons.ref()[:100]
        data["build"] = build()
        data["auto"] = autoupdate_status()
        return data
    except Exception:  # noqa: BLE001 - never an error page for a version line
        return {}


_BUILD: list[str] = []


def build() -> str | None:
    """'release' or 'development' (where this orch came from), or None without orch. Read once per process:
    a switch reinstalls orch and restarts this server."""
    if not _BUILD:
        try:
            from orch import addons

            _BUILD.append(addons.build())
        except Exception:  # noqa: BLE001 - never an error page for a version line
            return None
    return _BUILD[0]


def ticket_release(root: Path, tid: str) -> dict | None:
    """A finished ticket's line 'In release 30 (installed here)' / 'Merged, not released yet' (orch works it out
    from the merge commit and the installed release); None when there is nothing to say or it is unknown."""
    import re

    if not re.fullmatch(r"t_[a-z0-9]{6,16}", tid or ""):
        return None
    try:
        from orch import released, tickets

        return released.ticket_release(tickets.load(root, tid))
    except Exception:  # noqa: BLE001 - a line on a page: never an error
        return None


def _record_update(root: Path, pid: int) -> None:
    """The detached update's pid, kept in the add-on's run folder (display and cleanup only)."""
    try:
        from orch import runfiles

        runfiles.write_json(runfiles.run_dir(root, "dashboard") / "update.json", {"pid": pid})
    except (OSError, RuntimeError, ImportError):
        pass


def update_status(root: Path) -> dict | None:
    """The detached update's state for the page: running, or finished / failed (read once)."""
    return pagelaunch.take_update_status(root) if pagelaunch is not None else None


# ---- the automatic update

TICK_SECONDS = 60
_clicks = {"busy": 0, "last": 0.0}
_clicks_lock = threading.Lock()


class click:
    """`with update.click():` around a person's action (POST /api/act): no automatic update starts meanwhile
    or in the two minutes after it."""

    def __enter__(self):
        with _clicks_lock:
            _clicks["busy"] += 1
            _clicks["last"] = time.time()

    def __exit__(self, *exc):
        with _clicks_lock:
            _clicks["busy"] = max(0, _clicks["busy"] - 1)
            _clicks["last"] = time.time()
        return False


def autoupdate_status() -> dict:
    try:
        from orch import autoupdate

        return autoupdate.status()
    except Exception:  # noqa: BLE001
        return {}


def auto_note() -> dict | None:
    """The note Home shows after an automatic update (the new version and what changed, or why it failed)."""
    try:
        from orch import autoupdate

        return autoupdate.note()
    except Exception:  # noqa: BLE001
        return None


def dismiss_auto_note() -> None:
    try:
        from orch import autoupdate

        autoupdate.dismiss_note()
    except Exception:  # noqa: BLE001, S110 - the note stays; the next click tries again
        pass


def check_card() -> dict | None:
    """The Home card after an update whose self-check failed ("Go back to release N?")."""
    try:
        from orch import selfcheck

        return selfcheck.card()
    except Exception:  # noqa: BLE001 - an older orch: no card
        return None


def dismiss_check_card() -> None:
    try:
        from orch import selfcheck

        selfcheck.dismiss()
    except Exception:  # noqa: BLE001, S110 - the card stays; the next click tries again
        pass


def tick_once(root: Path, orch_bin, env_for, start=None) -> str:
    """One automatic-update look. `env_for()` gives the person's environment for the detached update."""
    try:
        from orch import autoupdate
    except ImportError:
        return "off"

    def run() -> int:
        pid = (start or start_detached)(["update"], orch_bin=orch_bin, cwd=root, env=env_for())
        _record_update(root, pid)
        return pid

    with _clicks_lock:
        busy, last = _clicks["busy"] > 0, _clicks["last"]
    try:
        return autoupdate.tick(root, run, last_click=last or None, clicking=busy)
    except Exception:  # noqa: BLE001 - a broken look must never stop the dashboard
        return "error"


def start_ticker(
    root: Path, orch_bin, env_for, every: float = TICK_SECONDS, stop: threading.Event | None = None
) -> threading.Thread | None:
    """The background look, in this dashboard's process (no daemon of its own). It ends when `stop` is
    set (the server closed)."""
    if start_detached is None:
        return None

    stop = stop or threading.Event()

    def loop():
        wait = min(every, 20)  # let the server come up first
        while not stop.wait(wait):
            tick_once(root, orch_bin, env_for)
            wait = every

    t = threading.Thread(target=loop, daemon=True, name="autoupdate")
    t.start()
    return t


# ---- Tool updates (ORCH-589): the helper tools and the other tools this workspace uses, their newest version,
# notes and an Update button. orch.toolupdates does the work; this only reads it and starts one update.


def tool_updates(root: Path, refresh: bool = False) -> dict:
    """Every tool with installed / newest version and notes (orch keeps the answers 6 hours)."""
    try:
        from orch import toolupdates

        return toolupdates.status(Path(root), refresh=refresh)
    except Exception:  # noqa: BLE001 - never an error page for a version line
        return {"tools": [], "updates": 0, "job": None}


def start_tool_update(root: Path, orch_bin, env, name: str, start=None) -> tuple[int, str]:
    """The person clicked Update on one tool: `orch tools update <name>` in the background (it keeps its own
    state, which the page reads back from tool_updates)."""
    import re
    import subprocess

    if pagelaunch is None:
        return 503, "Updating is not available in this install."
    if not (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name)):
        return 400, "Choose a tool."
    doc = tool_updates(root)
    job = doc.get("job") or {}
    if job.get("status") == "running":
        return 409, f"{job.get('label') or 'Another tool'} is being updated. Try again when it is done."
    have = {t.get("name"): t for t in doc.get("tools") or []}
    if not (have.get(name) or {}).get("can_update"):
        return 409, "There is no update orch can install for this tool."
    from orch import pagesession, procs

    argv = [*pagesession.argv0(orch_bin), "tools", "update", name]
    try:
        (start or subprocess.Popen)(
            argv,
            cwd=str(root),
            env=pagesession.child_env(env, orch_bin),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **procs.background_popen_kwargs(),
        )
    except OSError:
        return 503, "The update could not be started. Please try again."
    return 202, "Update started."


# ---- orch Companion (ORCH-1721): the Mac app that records calls for Meetings. The card on About & updates links
# to its newest release, picked like the app picks its own update (companion/mac/setup.swift): first the small
# file companion-latest.json on the fixed "companion-latest" release (a download from github.com, not counted
# against GitHub's limit for API asks), else the newest "companion-vX.Y.Z" GitHub release of the orch repo, not a
# draft or pre-release, with its "orch-Companion-X.Y.Z.zip". Always the main orch repo, also for an install from a
# fork. Asked about once a day for every workspace of this computer (orch.ghlook, ORCH-3044; a failed ask after an
# hour); nothing is sent but the GitHub request.

# the app reads 30 releases; 100 here keeps a margin when the repo has other releases
COMPANION_RELEASES = "https://api.github.com/repos/severinlindenmann/orch/releases?per_page=100"
COMPANION_LATEST = (
    "https://github.com/severinlindenmann/orch/releases/download/companion-latest/companion-latest.json"
)
COMPANION_PAGE = "https://github.com/severinlindenmann/orch/releases?q=companion"
COMPANION_EVERY = 24 * 3600
COMPANION_RETRY = 3600
COMPANION_LIST_EVERY = (
    7 * 24 * 3600
)  # with the file read, the API's list too at most once a week (as the app)
_COMPANION_TAG = re.compile(r"companion-v(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
_COMPANION_ZIP = re.compile(
    r"https://github\.com/severinlindenmann/orch/releases/download/companion-v[0-9.]+/orch-Companion-[0-9.]+\.zip"
)
_COMPANION_VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
_companion_lock = threading.Lock()


def pick_latest(doc) -> dict | None:
    """From companion-latest.json ({"v": 1, "version": "X.Y.Z", "zip": <url>}, written by release.sh): {version,
    url, page}, only when the zip is that version's file on its own companion-vX.Y.Z release."""
    if not isinstance(doc, dict) or doc.get("v") != 1 or isinstance(doc.get("v"), bool):
        return None
    v, url = doc.get("version"), doc.get("zip")
    if not isinstance(v, str) or not _COMPANION_VERSION.fullmatch(v) or not isinstance(url, str):
        return None
    want = (
        f"https://github.com/severinlindenmann/orch/releases/download/companion-v{v}/orch-Companion-{v}.zip"
    )
    if url != want:
        return None
    return {
        "version": v,
        "url": url,
        "page": f"https://github.com/severinlindenmann/orch/releases/tag/companion-v{v}",
    }


def pick_companion(rows) -> dict | None:
    """From the GitHub releases list: {version, url, page} of the newest Companion release, else None."""
    best = None
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or r.get("draft") is not False or r.get("prerelease") is not False:
            continue
        tag = r.get("tag_name") if isinstance(r.get("tag_name"), str) else ""
        hit = _COMPANION_TAG.fullmatch(tag)
        if not hit:
            continue
        v = ".".join(str(int(p)) for p in hit.groups())
        if v != tag.removeprefix("companion-v"):  # "01.2.3": not a plain version, as the app skips it
            continue
        want = f"orch-Companion-{v}.zip"
        url = next(
            (
                a.get("browser_download_url")
                for a in r.get("assets") or []
                if isinstance(a, dict) and a.get("name") == want
            ),
            None,
        )
        if not isinstance(url, str) or not _COMPANION_ZIP.fullmatch(url) or not url.endswith("/" + want):
            continue
        key = tuple(int(p) for p in hit.groups())
        if best is None or key > best[0]:
            page = r.get("html_url") if isinstance(r.get("html_url"), str) else ""
            ok_page = page.startswith("https://github.com/severinlindenmann/orch/releases/tag/")
            best = (key, {"version": v, "url": url, "page": page if ok_page else COMPANION_PAGE})
    return best[1] if best else None


def _companion_look(now: float) -> dict | None:
    """The newest Companion release: the small file first; the API's release list when the file is missing,
    and once a week anyway, so a file that was not updated never hides a newer release for long."""
    import json
    from urllib.request import Request, urlopen

    from orch import ghlook

    got = None
    try:
        req = Request(COMPANION_LATEST, headers={"Accept": "application/json"})
        with urlopen(req, timeout=6) as r:  # a fixed https address on github.com
            got = pick_latest(json.loads(r.read(64 * 1024)))
    except Exception:  # noqa: BLE001, S110 - no file yet, offline: the release list next
        pass
    listed = ghlook.shared_get("companion-list", 1)
    if (
        got
        and listed is not None
        and not ghlook.failed(listed)
        and ghlook.age(listed, now) < COMPANION_LIST_EVERY
    ):
        return got
    try:
        found = pick_companion(ghlook.api_json(COMPANION_RELEASES))
    except Exception:  # noqa: BLE001 - the file's answer stands
        return got
    ghlook.shared_put("companion-list", 1, {}, at=now)
    if got is None or (found and _vkey(found["version"]) > _vkey(got["version"])):
        return found or got
    return got


def _vkey(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split("."))


def companion_download(fetch=None, now=None) -> dict:
    """What the orch Companion card shows: {version, url, page} of the newest release, or only {page} (the
    release list) when GitHub could not be asked or has none. `fetch` (tests) gives the API's release list."""
    from orch import ghlook
    from orch.errors import Refused

    now = time.time() if now is None else now

    def kept():
        got = ghlook.shared_get("companion", 1)
        keep = COMPANION_RETRY if got is not None and ghlook.failed(got) else COMPANION_EVERY
        return got if got is not None and ghlook.age(got, now) < keep else None

    try:
        got = kept()
    except Refused:
        # no orch folder to keep the answer in (an ORCH_HOME orch refuses, ORCH-3100): the release list, and
        # GitHub is not asked on every opening of the page. Before, the request ended with no answer at all.
        return {"page": COMPANION_PAGE}
    if got is not None:
        return dict(got.get("value") or {"page": COMPANION_PAGE})
    with _companion_lock, ghlook.looking():  # one look for every dashboard of this computer
        got = kept()  # another one may have looked while this one waited
        if got is not None:
            return dict(got.get("value") or {"page": COMPANION_PAGE})
        try:
            found = pick_companion(fetch()) if fetch else _companion_look(now)
        except Exception:  # noqa: BLE001 - offline or GitHub refused: the card links the release list
            found = None
        value = found or {"page": COMPANION_PAGE}
        ghlook.shared_put("companion", 1, value, at=now, good=found is not None)
        kept = ghlook.shared_get("companion", 1)
        return dict((kept or {}).get("value") or value)
