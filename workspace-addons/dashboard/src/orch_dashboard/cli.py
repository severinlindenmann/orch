"""`orch dashboard` / `orch-dashboard`: serve, snapshot."""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import sys
import threading
import time
from pathlib import Path

from orch.plainargs import PlainParser

from . import remote, selfupdate, service, sockets
from .actions import SELF
from .data import find_workspace
from .server import DEFAULT_PORT, make_server, warm
from .snapshot import publish_snapshot, write_snapshot


def _taken(e: OSError) -> bool:
    """The port is in use. Windows says it with its own numbers (in use, or held exclusively)."""
    return e.errno == errno.EADDRINUSE or getattr(e, "winerror", None) in (10013, 10048)


def _bind_again(root: Path, port: int, wait: float = 15.0, listen=None):
    """A fixed port that is busy right after a self-update restart: the old process is the same pid and has
    closed its listener at exec, but a short-lived client socket of the machine may hold the number (the
    port came from the OS, so a busy host can use it as a source port). It frees within moments: retry until
    `wait`, then fail with the original error."""
    end = time.monotonic() + wait
    while True:
        try:
            return make_server(root, port, orch_bin=_orch_bin(), remote=listen)
        except OSError as e:
            if not _taken(e) or time.monotonic() >= end:
                raise
        time.sleep(0.1)


def _running_elsewhere(root: Path) -> dict | None:
    """This workspace's background dashboard when it is another process (a self-update restart is the same
    pid and must bind its own port again)."""
    try:
        rec = service._record(root)
        if not rec or rec.get("pid") == os.getpid():  # nothing recorded, or our own record: leave it alone
            return None
        cur = service.running(root, slow_ok=True)  # a busy one still holds its port (ORCH-3703)
    except (RuntimeError, OSError):
        return None
    return cur if cur and cur.get("pid") != os.getpid() else None


def _bind_fallback(root: Path, listen=None):
    """8420 is taken (another workspace): this workspace's own fallback ports first, the same on every start
    (service.fallback_ports), so the browser keeps its sign-in over a restart; any free port only when all
    of them are taken."""
    for p in service.fallback_ports(root):
        try:
            return make_server(root, p, orch_bin=_orch_bin(), remote=listen)
        except OSError:
            continue
    return make_server(root, 0, orch_bin=_orch_bin(), remote=listen)


def _orch_bin() -> str | None:
    """This Python's own orch (`-I -m orch`), never ORCH_BIN or PATH (H1). Without an importable orch (a
    stand-alone or test install) the old ORCH_BIN is all there is, and there is no key to protect either."""
    import importlib.util

    return SELF if importlib.util.find_spec("orch") else os.environ.get("ORCH_BIN") or None


def _setup_row(root: Path) -> dict:
    """This add-on's row in `orch doctor workspace` (ORCH-4729): only while other computers may open the
    dashboard. It says whether there is an address, never that a device really opened it. {} = no row."""
    from . import remote

    try:
        s = remote.settings(root)
    except remote.Invalid as e:
        return {"ok": False, "fact": "Other devices cannot open the dashboard.", "next": str(e)[:200]}
    if s is None:
        return {}
    where = remote.url(s)
    if where:
        return {"ok": True, "fact": f"Other devices open the dashboard at {where}."[:200], "next": None}
    return {
        "ok": False,
        "fact": "The dashboard has no address other devices can open.",
        "next": "Give this computer a name: orch dashboard remote on --name <name>",
    }


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def _hand_words(hand, text: str) -> None:
    """A refusal that is only words: raised and caught, so the count can tell which are orch's own (#6821)."""
    if hand is None:
        return
    try:
        raise ValueError(text)
    except ValueError as e:
        hand(e)


def main(argv: list[str] | None = None) -> int:
    ap = PlainParser(
        prog="orch dashboard", description="The dashboard of this workspace: tickets, questions and answers."
    )
    ap.add_argument(
        "--dir", default=".", help="workspace folder (default: current, searched upwards for .orch/)"
    )
    sub = ap.add_subparsers(dest="cmd")
    sv = sub.add_parser("serve", help="serve on 127.0.0.1 (default command)")
    sv.add_argument("--port", type=int, default=None)  # None: 8420, and the background one is reused
    sv.add_argument("--auto-port", action="store_true", help=argparse.SUPPRESS)  # 8420, else any free port
    sv.add_argument(
        "--ready-file", help=argparse.SUPPRESS
    )  # background run: bound port written here after bind
    svc = {}
    for name, text in (
        ("start", "serve in the background"),
        ("stop", "stop the background dashboard"),
        ("restart", "stop it, end an old copy that still holds its port, start it again"),
        ("status", "is it running, and where?"),
    ):
        svc[name] = sub.add_parser(name, help=text)
        svc[name].add_argument("--json", action="store_true")
    svc["start"].add_argument(
        "--port", help="always use this port for this workspace (kept across restarts); auto: forget it"
    )
    op = sub.add_parser("open", help="open the dashboard in your browser, signed in")
    op.add_argument("--json", action="store_true")
    rm = sub.add_parser("remote", help="let other computers open the dashboard (after the sign-in)")
    rm.add_argument("action", nargs="?", choices=("on", "off", "status"), default="status")
    rm.add_argument(
        "--listen",
        help="address to listen on (default: the private network address; 127.0.0.1 with --url; 0.0.0.0: all)",
    )
    rm.add_argument("--url", help="the https address of a gateway on this computer in front of the dashboard")
    rm.add_argument("--port", help="the fixed port other computers use")
    rm.add_argument("--name", help="the name other computers use for this computer")
    rm.add_argument("--json", action="store_true")
    sub.add_parser(
        "setup-check", help="can your other devices open the dashboard? (for orch doctor workspace)"
    )
    he = sub.add_parser("health", help="what held the page up lately: the Health card on Home")
    he.add_argument("--json", action="store_true")
    sn = sub.add_parser("snapshot", help="write a static read-only HTML snapshot")
    sn.add_argument("--out", default="dashboard-snapshot.html")
    sn.add_argument(
        "--with-addons", action="store_true", help="include add-on tabs and ticket rows (left out by default)"
    )
    sn.add_argument("--publish", action="store_true", help="publish it as a private publish app")
    retired = _retired(sys.argv[1:] if argv is None else argv, lambda e: _hand(e, ap, argv))
    if retired:
        return retired
    args = ap.parse_args(argv)
    args.hand = lambda e: _hand(e, ap, argv)
    root = find_workspace(Path(args.dir))
    if root is None:
        text = "No orch workspace here (no .orch/ folder). Run `orch init` first."
        _hand_words(args.hand, text)
        print(text, file=sys.stderr)
        return 2
    if args.cmd in ("start", "stop", "restart", "status"):
        return _service(args, root)
    if args.cmd == "open":
        return _open(args, root)
    if args.cmd == "setup-check":
        print(json.dumps(_setup_row(root)))
        return 0
    if args.cmd == "health":
        from .parts import health_doc, read_note

        rows = [f"Slow: {r['words']}, {r['seconds']:.0f} s" for r in read_note(root)]
        print(json.dumps(health_doc(root)) if args.json else "\n".join(rows) or "The page is not slow.")
        return 0
    if args.cmd == "remote":
        return _remote(args, root)
    if args.cmd == "snapshot":
        if args.publish:
            return publish_snapshot(root, with_addons=args.with_addons)
        print(write_snapshot(root, Path(args.out), args.with_addons))
        return 0
    selfupdate.reap_inherited()  # before anything is started here (ORCH-6799)
    explicit = getattr(args, "port", None) is not None
    port = args.port if explicit else DEFAULT_PORT
    if not explicit and not getattr(args, "auto_port", False) and not getattr(args, "ready_file", None):
        # orch dashboard start --port <n> keeps it for the foreground run too
        port = _kept(root) or DEFAULT_PORT
    if not explicit and not getattr(args, "auto_port", False) and not getattr(args, "ready_file", None):
        cur = _running_elsewhere(root)
        if cur:  # a person typed `orch dashboard` while the background one runs: its link, no traceback
            print(f"The dashboard already runs for {root.name}: {service.url(cur['port'])}")
            return 0
    service.one_way_to_start()
    listen, why = _listen(root)
    try:
        try:
            srv = make_server(root, port, orch_bin=_orch_bin(), remote=listen)
        except OSError as e:
            if getattr(args, "auto_port", False):
                srv = _bind_fallback(root, listen)  # another workspace has 8420
            elif _taken(e):
                srv = _bind_again(
                    root, port, listen=listen
                )  # a self-update restart keeps its port (see _bind_again)
            else:
                raise
    except OSError as e:
        if not _taken(e):
            raise
        if pid := service.own_holder(root, port):
            print(
                f"The dashboard itself (pid {pid}) already listens on port {port}: {service.url(port)}",
                file=sys.stderr,
            )
            return 1
        print(
            f"Port {port} is taken by another program. Start the dashboard in the background with "
            f"orch start, or pick another port: orch dashboard serve --port <number>",
            file=sys.stderr,
        )
        return 1
    if srv.state_cache.orch_bin == SELF:
        warm(srv)  # the first state is ready by the time a page asks (ORCH-522)
    failed = sockets.failed_all(srv.remote_failed, lambda pid: service.is_own(root, pid))
    # before the ready file: the start that waits for it reads this
    if getattr(args, "ready_file", None) or not _running_elsewhere(root):  # never over the background one's
        sockets.save(root, [sockets.bad_setting(why)] if why else failed, None if why else listen or [])
    if getattr(args, "ready_file", None):
        service.write_ready(Path(args.ready_file), srv.server_address[1])
    service.watch_superseded(root, srv)  # a later start replaced this one: it ends (ORCH-3967)
    print(f"orch dashboard for {root.name}: http://127.0.0.1:{srv.server_address[1]}  (Ctrl+C to stop)")
    if why:
        print(f"Other computers cannot open it: {why}", flush=True)
    for line in sockets.lines(failed):
        print(line, flush=True)
    if srv.remote_servers:
        for other in srv.remote_servers:
            threading.Thread(target=other.serve_forever, daemon=True, name="remote").start()
            host, rport = other.server_address[:2]
            print(f"Other computers: port {rport} on {host} (sign in with a link from orch)", flush=True)
            if host == remote.ALL:
                print("Other computers: listening on all addresses, also the local network", flush=True)
        if note := _older_note(root):
            print(f"Other computers: {note}", flush=True)
    with contextlib.suppress(ImportError, AttributeError):  # no orch in this Python, an older core
        from orch import ticketindex

        ticketindex.rest_between_full_looks()  # ORCH-5790: this process stays on
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


AGENT_RESTART_WARNING = (
    "a helper's restart of a dashboard that other computers open leaves them locked out. "
    "Restart it yourself: orch stop, then orch start."
)


def _by_agent() -> bool:
    from orch import tickets

    return bool(tickets.agent_tool())


def _remote_on(root: Path) -> bool:
    return _listen(root)[0] is not None


def _listen(root: Path):
    """(address, port) for other computers from the [dashboard] setting, a list of them for an older
    all-addresses setting (ORCH-4391), or None; a broken setting says why."""
    try:
        s = remote.settings(root)
    except Exception as e:  # noqa: BLE001 - a bad setting leaves the dashboard local, never down
        return None, str(e)
    if not s:
        return None, None
    found = remote.addresses(s)
    return (found[0] if len(found) == 1 else found), None


def _older_note(root: Path) -> str:
    try:
        s = remote.settings(root)
    except Exception:  # noqa: BLE001 - _listen already said why
        return ""
    return remote.older_note(s) if s else ""


def _not_open(root: Path, want: dict) -> tuple[list[dict], bool]:
    """The sockets for other computers the running dashboard could not open (ORCH-4446), and whether it started
    before `want` was set (it listens there only after a restart)."""
    try:
        cur = service.running(root, slow_ok=True)
    except (RuntimeError, OSError):
        return [], False
    if not cur:
        return [], False
    return sockets.read(root, cur["pid"]), sockets.needs_restart(root, cur["pid"], remote.addresses(want))


def _remote(args, root: Path) -> int:
    def out(data: dict, text: str) -> None:
        print(json.dumps(data) if args.json else text)

    try:
        if args.action == "on":
            if not args.port:
                raise remote.Invalid("Say which port other computers use: --port <number>.")
            s = remote.turn_on(root, args.listen, args.port, args.name, args.url)
        elif args.action == "off":
            remote.turn_off(root)
            s = None
        else:
            s = remote.settings(root)
    except remote.Invalid as e:
        if hand := getattr(args, "hand", None):
            hand(e)
        print(
            json.dumps({"error": str(e)}) if args.json else f"Refused: {e}",
            file=None if args.json else sys.stderr,
        )
        return 2
    problems, later = _not_open(root, s) if args.action == "status" and s else ([], False)
    if s is None:
        text = "Other computers cannot open the dashboard (off)."
    else:
        where = remote.url(s) or f"port {s['port']} of this computer"
        if later:
            text = f"Other computers can open the dashboard at {where} after a restart: orch stop, then orch start."
        elif any(p.get("address") in (None, s["listen"]) for p in problems):
            text = f"Other computers should open the dashboard at {where}, but cannot now."
        else:
            text = (
                f"Other computers can open the dashboard at {where} after the sign-in."
                " How people sign in there: orch login --status."
            )
        text = " ".join([text, *sockets.lines(problems)])
        if s["listen"] == remote.ALL:
            text += (
                " It listens on all addresses, also the local network."
                f" Only the private network: orch dashboard remote on --port {s['port']}"
            )
        elif s.get("url"):
            text += f" The gateway passes it on to port {s['port']} on {s['listen']}."
        if note := remote.older_note(s):
            text += " " + note
    if args.action != "status":
        text += " Restart the dashboard to apply it: orch stop, then orch start."
    data = {"on": s is not None, **({**s, "url": remote.url(s)} if s else {})}
    out({**data, **({"problems": problems} if problems else {})}, text)
    return 0


RETIRED_TEXT = "{} was retired. Sign in with orch login; for another device see orch login --status."


def _retired(argv: list[str], hand=None) -> int:
    """The commands Login 4 retired (ORCH-3034): `orch dashboard token …`, `orch dashboard remote link`,
    `orch dashboard open --print`. They say how to sign in now instead of an unknown-command error. 0: not one of
    them."""
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a == "--dir":
            skip = True
        elif not a.startswith("--dir="):
            rest.append(a)
    words = [a for a in rest if not a.startswith("-")]
    if words[:1] == ["token"]:
        cmd = "orch dashboard token"
    elif words[:2] == ["remote", "link"]:
        cmd = "orch dashboard remote link"
    elif words[:1] == ["open"] and "--print" in rest:
        cmd = "orch dashboard open --print"
    else:
        return 0
    text = RETIRED_TEXT.format(cmd)
    _hand_words(hand, text)
    if "--json" in rest:
        print(json.dumps({"error": "retired", "text": text}))
    else:
        print(f"Refused: {text}", file=sys.stderr)
    return 2


OPEN_COMMAND = "orch login"  # the command the sign-in notice names (orch.pagesession.SIGNIN_MSG, ORCH-3032)


def _open(args, root: Path) -> int:
    """`orch dashboard open`: open the running dashboard in the person's browser, signed in (a fresh one-time
    sign-in link). A person only: under an agent tool it is refused (an agent never signs in as the person)."""
    from orch import pagelaunch, tickets

    def fail(text: str, code: str) -> int:
        _hand_words(getattr(args, "hand", None), text)
        print(
            json.dumps({"error": code}) if args.json else f"Refused: {text}",
            file=None if args.json else sys.stderr,
        )
        return 2

    if tickets.agent_tool() is not None and not pagelaunch.is_test_workspace(root):
        return fail(f"Only a person can sign in. Run {OPEN_COMMAND} in your own terminal.", "agent")
    cur = service.running(root, patient=True)  # the sign-in link goes only to a proven dashboard
    if not cur:
        return fail("The dashboard is not running. Start it with: orch start", "not running")
    local = service.url(cur["port"])
    why: list = []
    token = pagelaunch.write_launch_token(root, "dashboard", why=why)
    if not token:  # never open a page without the sign-in and call it signed in
        return fail(why[0] if why else pagelaunch.NO_LINK, "no token")
    if not pagelaunch.open_browser(f"{local}/#launch={token}"):
        return fail(
            "No browser could be opened here. To sign in from another device: orch login --status",
            "no browser",
        )
    print(json.dumps({"opened": local}) if args.json else f"Opened the dashboard, signed in: {local}")
    return 0


def _warnings(problems: list[dict]) -> list[str]:
    return [f"Warning: {x}" for x in sockets.lines(problems)]


def _service(args, root: Path) -> int:
    if args.cmd in ("stop", "restart"):
        # Check the resolved --dir target too, including direct add-on invocations.
        from orch import service_guard
        from orch.errors import Refused

        try:
            service_guard.require_change(root)
        except Refused as e:
            if hand := getattr(args, "hand", None):
                hand(e)
            print(f"Refused: {e}", file=sys.stderr)
            if args.json:
                print(json.dumps({"error": str(e)}))
            return 2

    def out(data: dict, text: str) -> None:
        print(json.dumps(data) if args.json else text)

    warn = (
        AGENT_RESTART_WARNING
        if args.cmd in ("start", "stop", "restart") and _remote_on(root) and _by_agent()
        else None
    )
    if warn and not args.json:
        print(f"Warning: {warn}", file=sys.stderr)
    if args.cmd == "restart":
        try:
            service.stop(root)
            cur = service.start(root)
        except (RuntimeError, remote.Invalid) as e:
            if hand := getattr(args, "hand", None):
                hand(e)
            print(
                json.dumps({"error": str(e)}) if args.json else f"Refused: {e}",
                file=None if args.json else sys.stderr,
            )
            return 1
        u = service.url(cur["port"])
        problems = sockets.read(root, cur["pid"])
        out(
            {
                "running": True,
                "pid": cur["pid"],
                "url": u,
                **({"problems": problems} if problems else {}),
                **({"warning": warn} if warn else {}),
            },
            "\n".join([f"Dashboard restarted for {root.name}: {u}", *_warnings(problems)]),
        )
        return 0
    if args.cmd == "start":
        try:
            if args.port is not None:
                service.keep_port(root, args.port)
            cur = service.start(root)
        except (RuntimeError, remote.Invalid) as e:
            if hand := getattr(args, "hand", None):
                hand(e)
            print(
                json.dumps({"error": str(e)}) if args.json else f"Refused: {e}",
                file=None if args.json else sys.stderr,
            )
            return 2
        u = service.url(cur["port"])
        kept = _kept(root)
        problems = sockets.read(root, cur["pid"])
        out(
            {
                "running": True,
                "pid": cur["pid"],
                "url": u,
                **({"kept_port": kept} if kept else {}),
                **({"problems": problems} if problems else {}),
                **({"warning": warn} if warn else {}),
            },
            "\n".join(
                [
                    f"Dashboard for {root.name}: {u}{_kept_note(kept)}  (stop: orch dashboard stop)",
                    *_warnings(problems),
                ]
            ),
        )
    elif args.cmd == "stop":
        try:
            res = service.stop(root)
        except RuntimeError as e:  # it is ours and still runs: orch stop keeps its record (ORCH-3361)
            out({"stopped": False, "error": str(e)}, str(e))
            return 1
        if res == "stopped":
            out({"stopped": True, **({"warning": warn} if warn else {})}, "Dashboard stopped.")
        elif res == "not running":
            out({"stopped": False}, "The dashboard was not running.")
        else:
            note = (
                "A file in .orch/run/dashboard/ names a process that is not this dashboard; nothing was stopped."
                if res == "not verified"
                else res
            )
            out({"stopped": False, "note": note}, note)
    else:
        try:
            cur = service.running(root, slow_ok=True)
        except RuntimeError:
            cur = None
        data = {"running": bool(cur), **({"pid": cur["pid"], "url": service.url(cur["port"])} if cur else {})}
        kept = _kept(root)
        if kept:
            data["kept_port"] = kept
        out(
            data,
            f"Dashboard running: {data['url']}{_kept_note(kept)}"
            if cur
            else "The dashboard is not running." + (f" It starts on port {kept}: orch start" if kept else ""),
        )
        return 0 if cur else 1
    return 0


def _kept(root: Path) -> int | None:
    try:
        return service.kept_port(root)
    except Exception:  # noqa: BLE001 - status never fails on a broken setting; start says why
        return None


def _kept_note(kept: int | None) -> str:
    return " (its port is kept for this workspace)" if kept else ""


if __name__ == "__main__":
    sys.exit(main())
