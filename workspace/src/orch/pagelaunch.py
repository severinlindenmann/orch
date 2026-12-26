"""Opening a page (dashboard, Insights) from the CLI: the one-time launch token, the resume cookie that
keeps an open tab logged in across a restart, the browser opener and the update status the page shows.

This is the login of a page session: the person opens the page from orch, the token in the link's fragment
is spent once, and the page then holds a cookie plus a page secret (see pagesession.py).
"""

from __future__ import annotations

import contextlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

from orch import home as orch_home
from orch import winacl, winfinish
from orch.errors import Refused


def key_dir(root: Path, create: bool = True) -> Path:
    """The private folder the launch, resume and update files live in."""
    return orch_home.key_dir(root, create=create)


LAUNCH_SERVERS = ("dashboard", "insights")
_ALWAYS_SHIPPED = ("dashboard",)  # every other launch server needs its add-on shipped by this orch


def launch_server_ok(server) -> bool:
    """A launch server orch can start a page session for: the dashboard as before; any other one
    (Insights) only once this orch ships its add-on (addons.SHIPPED_ADDONS: a shipped manifest), never on the
    name alone."""
    if server not in LAUNCH_SERVERS:
        return False
    if server in _ALWAYS_SHIPPED:
        return True
    from orch import addons

    return server in addons.SHIPPED_ADDONS


def is_test_workspace(root: Path) -> bool:
    """A test install AND a workspace whose realpath is under the literal <account home>/.orch-test (Windows:
    <profile folder>\\.orch-test, case-insensitive)."""
    account = orch_home.account_home()
    return (
        orch_home.install_kind() == "test"
        and orch_home._prefix_is_real_dir(account)
        and orch_home._under(os.path.realpath(root), orch_home._join(account, ".orch-test"))
    )


def printable_launch_url(root: Path, server: str, base_url: str) -> str:
    """`orch start --print-launch-url`: a one-time sign-in link, printed. Retired for people (ORCH-3034, Login
    4: `orch login` opens the page signed in, another device signs in with password and code, through the
    relay or with a link from Settings > Sign-in). Kept only as the hook of the test harnesses on a dev or
    test install, never under an agent tool (except a test install in a test folder). Single use,
    PRINTED_LIFE."""
    from orch import tickets

    if orch_home.install_kind() == "normal":
        raise Refused(PRINT_RETIRED)
    if tickets._helper_tool() is not None and not is_test_workspace(root):
        raise Refused("Only a person can print a sign-in link. Run orch start in your own terminal.")
    why: list = []
    token = write_launch_token(root, server, life=PRINTED_LIFE, why=why)  # the ONE writer (below), single use
    if token is None:
        raise Refused(why[0] if why else NO_LINK)
    return f"{base_url.rstrip('/')}/#launch={token}"


PRINT_RETIRED = (
    "Printed sign-in links were retired. Sign in with orch login; for another device see orch login --status."
)


_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")  # a computer name or IPv4 address, no port, no path


def remote_base(root: Path, server: str) -> str | None:
    """The address other computers use for this page server when it listens for them (the dashboard's
    [dashboard] listen, listen_port and listen_name settings), read from the settings file here and never
    taken from the add-on. Without a name:
    the one listen address. None when off, without either, or not a valid name and port."""
    if server != "dashboard":
        return None
    from orch import config

    try:
        table = config.read(root).get("dashboard")
    except Refused:
        return None
    if not isinstance(table, dict) or not table.get("listen"):
        return None
    if table.get("listen_url") not in (None, ""):  # a gateway on this computer (ORCH-4310): its address only
        return gateway_url(table.get("listen_url")) if str(table.get("listen")).startswith("127.") else None
    name, port = table.get("listen_name"), table.get("listen_port")
    if name in (None, ""):
        name = _single_address(table.get("listen"))  # `remote on` without --name (ORCH-5419)
    if not isinstance(name, str) or len(name) > 253 or not _HOST_NAME.fullmatch(name.lower()):
        return None
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        return None
    return f"http://{name.lower()}:{port}"


def _single_address(listen: object) -> str | None:
    """The listen setting when it is one address other computers can open: not all addresses, not this
    computer only."""
    try:
        a = ipaddress.IPv4Address(listen) if isinstance(listen, str) else None
    except ValueError:
        return None
    return None if a is None or a.is_unspecified or a.is_loopback else str(a)


def gateway_url(v: object) -> str | None:
    """`https://<name>[:<port>]` of a gateway in front of the dashboard (ORCH-4310), lower case, without a
    path, a user, a query or the default port; None when it is not such an address."""
    if not isinstance(v, str) or len(v) > 300:
        return None
    m = re.fullmatch(r"https://([^/:?#@\s]+)(?::(\d{1,5}))?/?", v.strip(), re.IGNORECASE)
    if not m:
        return None
    name, port = m.group(1).lower().rstrip("."), m.group(2)
    if len(name) > 253 or not _HOST_NAME.fullmatch(name):
        return None
    if port is not None and (port.startswith("0") or not 1 <= int(port) <= 65535):
        return None
    return f"https://{name}" + (f":{int(port)}" if port and int(port) != 443 else "")


# ---- The standing sign-in link (a bookmark, `/go/<secret>`) is retired (ORCH-3034, Login 4). The dashboard
# answers every /go/ address with the sign-in page and a note on how to sign in now, and removes the old
# secret file when it starts (remove_standing_link), so an old bookmark opens nothing by itself.

_GO_FILE = "go-dashboard.key"


def remove_standing_link(root: Path) -> bool:
    """Remove the retired bookmark's secret (migration, ORCH-3034). True when there was one."""
    try:
        (orch_home.key_dir(root, create=False) / _GO_FILE).unlink()
    except (FileNotFoundError, Refused, OSError):
        return False
    return True


NO_LINK = "A sign-in link could not be made. Try again in a moment."
LAUNCH_LIFE = 30  # seconds: the token is single use and dies on the first page load
PRINTED_LIFE = 600  # seconds a printed sign-in link lasts: time to open it on another computer


def write_launch_token(
    root: Path, server: str, life: int = LAUNCH_LIFE, why: list | None = None
) -> str | None:
    """The one-time token that bootstraps a page session: <key folder>/launch-<server>.token (0600, once,
    `life` seconds). Returned to the code that opens the browser at `#launch=<token>` (a URL fragment) or, for
    a person, printed by `orch start --print-launch-url`; never logged. On None, `why` gets the reason a
    person can act on (the orch folder refused), when there is one."""
    if not launch_server_ok(server):
        raise Refused("Unknown page server.")  # a local or marketplace add-on never gets a launch token
    try:
        d = orch_home.key_dir(root)
        token = secrets.token_urlsafe(24)
        orch_home._write_private(d / f"launch-{server}.token", f"{token}\n{int(time.time()) + life}\n")
        return token
    except Refused as e:
        if why is not None:
            why.append(str(e))
        return None
    except OSError:
        return None


def consume_launch_token(root: Path, server: str, token: str) -> bool:
    """Compare with the file; the link is spent (the file deleted) when it matches, has expired or can't be
    read. A wrong token leaves it (ORCH-3724): any well-formed POST /session used to burn the person's
    pending one-time link, which then said "already used". Guessing stays hopeless (144 random bits, a short
    life)."""
    if not launch_server_ok(server):
        return False
    try:
        d = orch_home.key_dir(root, create=False)
        f = d / f"launch-{server}.token"
        with orch_home._key_lock(d):
            spent = True
            try:
                lines = orch_home._read_guarded(f).decode("utf-8").split()
                ok = len(lines) == 2 and lines[1].isdigit() and int(lines[1]) > time.time()
                match = ok and hmac.compare_digest(lines[0].encode(), token.encode())
                spent = match or not ok
                return match
            finally:
                if spent:
                    with contextlib.suppress(OSError):
                        f.unlink()  # single use (a loose or expired file is spent too)
    except (Refused, OSError, ValueError):
        return False


def opener_env() -> dict:
    """The browser opener's environment, built from scratch (never inherited): no BROWSER, no *_BROWSER, no
    GIO_* / XDG_* overrides, no LD_* / DYLD_* / PYTHON*, a fixed PATH. Only what a desktop session needs."""
    if sys.platform == "darwin":
        keep = ("HOME",)
    else:
        keep = ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "HOME", "DBUS_SESSION_BUS_ADDRESS")
    return {"PATH": "/usr/bin:/bin", **{k: os.environ[k] for k in keep if k in os.environ}}


def open_browser(url: str) -> bool:
    """Open `url` (it may hold a launch token in its fragment) in the person's browser by an absolute-path
    helper with a FIXED CLEAN environment and cwd "/", never a bare name from PATH or cwd and never the
    caller's BROWSER/PATH/LD_*: macOS /usr/bin/open, Linux xdg-open from a system folder. Windows os.startfile
    uses the registry's file association, not environment variables. No other process gets the token."""
    import subprocess

    try:
        if sys.platform == "win32":
            os.startfile(url)  # type: ignore[attr-defined]  # noqa: S606
            return True
        if sys.platform == "darwin":
            cmd = ["/usr/bin/open", url]
        else:
            helper = next(
                (p for p in ("/usr/bin/xdg-open", "/usr/local/bin/xdg-open") if os.access(p, os.X_OK)), None
            )
            if helper is None:
                return False
            cmd = [helper, url]
        subprocess.Popen(  # noqa: S603
            cmd,
            cwd="/",
            env=opener_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False


def dashboard_url(root: Path, page: str) -> tuple[str | None, str | None]:
    """(the address of this workspace's dashboard, None) for an add-on that opens its page `page` in it; the
    dashboard is started when it is on but not running. Else (None, why there is none)."""
    from orch import addons, services

    if "dashboard" not in addons.active_manifests(root):
        return None, f"{page} shows in the dashboard, which is off here. Turn it on: orch addon add dashboard"
    key = str(root.resolve())

    def find():
        return next(
            (services.local_url(e.get("url")) for e in services.running()
             if e["workspace"] == key and e["addon"] == "dashboard" and services.local_url(e.get("url"))),
            None,
        )  # fmt: skip

    url = find()
    if url is None:
        row = next(iter(services.start(root, only={"dashboard"})), {})
        url = services.local_url(row.get("url")) or find()
        if url is None:
            return None, "The dashboard did not start" + (
                f": {row['error']}" if row.get("error") else ". Run orch start."
            )
    return url.rstrip("/"), None


def launch_url(root: Path, server: str, url: str) -> str:
    """`url` with a fresh launch token in the fragment, for the code that opens the browser for a person."""
    try:
        token = write_launch_token(root, server)
    except Refused:
        return url  # not a page server: no token
    return f"{url}#launch={token}" if token else url


RESUME_LIFE = (
    900  # seconds a restarting page server may adopt the session cookie of the page that asked for an update
)


def write_resume_cookie(root: Path, server: str, cookie: str, secret: str) -> bool:
    """Called by a page server just before it lets an update (which restarts it) run: the restarted server
    adopts this cookie and page secret once, so the person's open tab keeps its session (no extra click).
    Narrow on purpose: one server, one use, 15 minutes, written only after a person's click."""
    if (
        server != "dashboard"
        or not isinstance(cookie, str)
        or not isinstance(secret, str)
        or not 20 <= len(cookie) <= 80
        or not 20 <= len(secret) <= 80
    ):
        return False
    try:
        orch_home._write_private(
            orch_home.key_dir(root) / f"resume-{server}.cookie",
            f"{cookie}\n{secret}\n{int(time.time()) + RESUME_LIFE}\n",
        )
        return True
    except (Refused, OSError):
        return False


RESTART_ARM_LIFE = 600  # seconds an add-on change keeps the other open page servers ready to hand over


def arm_restart(root: Path) -> bool:
    """Called by the dashboard after a person's click that restarts the services (an add-on add/remove):
    for a few minutes the page server may write its own resume cookie (write_resume_cookie), so
    its open tabs keep their session too. The marker is in the private key folder, which an agent can not
    write. It grants nothing by itself: no cookie is stored unless a page server with an authenticated tab
    sees it."""
    try:
        orch_home._write_private(
            orch_home.key_dir(root) / "restart-armed", f"{int(time.time()) + RESTART_ARM_LIFE}\n"
        )
        return True
    except (Refused, OSError):
        return False


def disarm_restart(root: Path) -> None:
    """A page server that has just (re)started ends the arm window: a later restart (one an agent causes)
    must not find it still armed and get a session handed over without a click."""
    with contextlib.suppress(Refused, OSError):
        (orch_home.key_dir(root, create=False) / "restart-armed").unlink(missing_ok=True)


def restart_armed(root: Path) -> int | None:
    """The expiry (epoch seconds) of a live arm_restart marker, else None. Any error: not armed."""
    try:
        d = orch_home.key_dir(root, create=False)
        raw = orch_home._read_guarded(d / "restart-armed").decode("ascii").strip()
    except (Refused, OSError, ValueError, winacl.Unknown):
        return None
    if raw.isdigit() and time.time() < int(raw) <= time.time() + RESTART_ARM_LIFE:
        return int(raw)
    return None


def take_resume_session(root: Path, server: str, why: list | None = None) -> tuple[str, str] | None:
    """The (cookie, page secret) a restarted server may adopt, once; the file is removed whatever it holds."""
    if server != "dashboard":
        return None
    try:
        d = orch_home.key_dir(root, create=False)
        f = d / f"resume-{server}.cookie"
        with orch_home._key_lock(d):
            try:
                lines = orch_home._read_guarded(f).decode("utf-8").split()
            except winacl.Unknown:
                if why is not None:
                    why.append("Windows could not read the resume file; it is kept for the next start")
                return None  # Windows could not read it just now: keep the file for the next start (15 min)
            except FileNotFoundError:
                return None  # nothing to adopt (a normal start)
            except Exception as e:  # noqa: BLE001 - any other refusal: the file is spent, nothing is adopted
                if why is not None:
                    why.append(f"the resume file was refused ({type(e).__name__})")
                with contextlib.suppress(OSError):
                    f.unlink()
                return None
            try:
                f.unlink()  # one use, whatever it holds
            except FileNotFoundError:
                pass
            except OSError:  # cannot prove it is spent (a Windows scanner holds it): adopt nothing
                if why is not None:
                    why.append("the resume file could not be removed")
                return None
    except (Refused, OSError, ValueError):
        return None
    if (
        len(lines) == 3
        and lines[2].isdigit()
        and int(lines[2]) > time.time()
        and 20 <= len(lines[0]) <= 80
        and 20 <= len(lines[1]) <= 80
    ):
        return lines[0], lines[1]
    if why is not None:
        why.append("the resume file had expired or was damaged")
    return None


# ------------------------------------------------------------------------------------------- update status

UPDATE_TIMEOUT = 1800  # seconds: a hung install is stopped after 30 minutes


def write_update_status(
    root: Path, state: str, reason: str = "", *, finish_offset: int | None = None
) -> None:
    """running | finished | failed, with a short plain reason (no secrets): what the page shows afterwards."""
    if state not in ("running", "finished", "failed"):
        return
    with contextlib.suppress(Refused, OSError):
        d = orch_home.key_dir(root)
        with orch_home._key_lock(d):
            orch_home._write_private(
                d / "update-status.json",
                json.dumps(
                    {
                        "state": state,
                        "reason": reason[:200],
                        "at": int(time.time()),
                        **({"finish_offset": finish_offset} if finish_offset is not None else {}),
                    }
                ),
            )


def _runner_gone(data: dict) -> bool:
    """A "running" status older than the runner lets an install take (UPDATE_TIMEOUT, then it stops it and
    writes "failed"): the runner itself is gone. A time in the future (the clock went back) counts as old."""
    at = data.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return True
    return not -60 <= time.time() - at <= UPDATE_TIMEOUT + 120


def take_update_status(root: Path) -> dict | None:
    """The detached update's result for the page. A finished or failed result is read ONCE (then cleared); a
    running one stays while its runner can still be at work (_runner_gone: then it is a failed one)."""
    try:
        d = orch_home.key_dir(root, create=False)
        with orch_home._key_lock(d):
            f = d / "update-status.json"
            data = json.loads(orch_home._read_guarded(f).decode("utf-8"))
            if isinstance(data, dict) and "finish_offset" in data:
                from orch import addons

                home = addons.home()
                if winfinish.pending(home) or winfinish.updating(home):
                    return {"state": "running", "reason": ""}
                ok = winfinish.result_ok_since(home, data["finish_offset"])
                data = {
                    "state": "finished" if ok else "failed",
                    "reason": "" if ok else winfinish.fail_reason_since(home, data["finish_offset"]),
                }
            elif isinstance(data, dict) and data.get("state") == "running" and _runner_gone(data):
                # the runner ended without a result (the computer restarted, it was stopped): say so once,
                # or the page waits for ever and Settings never offers Update again
                # (the page puts "The update did not finish: " in front of the reason)
                data = {"state": "failed", "reason": "the computer restarted or the update was stopped"}
            if isinstance(data, dict) and data.get("state") in ("finished", "failed"):
                with contextlib.suppress(OSError):
                    f.unlink()
    except (Refused, OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("state") not in ("running", "finished", "failed"):
        return None
    out = {"state": data["state"], "reason": str(data.get("reason") or "")[:200]}
    if data["state"] == "finished":  # the new install's release number, for "Updated to orch N."
        try:
            from orch import updateinfo

            rel = updateinfo.installed().get("release")
            if rel:
                out["release"] = rel
        except Exception:  # noqa: BLE001 - unknown: the page keeps the old text
            pass
    return out
