"""orch fleet: apply, server setup|check|confirm|status (contract: contracts/addons/fleet/README.md).

apply --plan shows what a run would add, change or keep, from the saved state. apply (as root) makes the
workspaces of the file on this server: users, folders, orch, add-ons, model key and budget; relay, publish and
dashboards come with part 2.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import shlex
import sys
from pathlib import Path

from orch.plainargs import PlainParser

from . import firewall, runstate, setupflags, store
from . import plan as planmod
from .fleetfile import Refused, load


def _secret_check(text: str) -> None:
    try:
        from orch import secretscan
    except ImportError:  # the core is always there when orch runs the add-on; never a silent pass
        raise Refused("Could not check the fleet file for secrets. Update orch and try again.") from None
    found = secretscan.find(text)
    if found:
        raise Refused("The fleet file holds what looks like a secret value: "
                      + secretscan.refusal(found, None, text)
                      + " Put the value in the store and write only the item name in the file.")  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    p = PlainParser(prog="orch fleet", description="Set up a whole orch installation from one file.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("apply", help="show (--plan) what the fleet file would change on this server")
    a.add_argument("file", help="the fleet file (fleet.yaml)")
    a.add_argument("--plan", action="store_true", help="only show what would change; change nothing")
    a.add_argument("--json", action="store_true", help="machine-readable output")
    c = sub.add_parser("check", help="check that the whole installation of the file works")
    c.add_argument("file", help="the fleet file (fleet.yaml)")
    c.add_argument("--server", help="run from another machine: the server's ssh name (user@host)")
    c.add_argument(
        "--server-file", default="/etc/orch-fleet/fleet.yaml", help="the file's place on the server"
    )
    c.add_argument("--public-ip", help="the server's public address (default: the relay host name's)")
    c.add_argument("--ticket", help="attach the report to this ticket and record each check there")
    c.add_argument("--no-agent", action="store_true", help="skip the model key check of each workspace")
    c.add_argument("--run", help=argparse.SUPPRESS)
    c.add_argument("--json", action="store_true", help="machine-readable output")
    sv = sub.add_parser("server", help="relay and publish on this server (run as root)")
    ssub = sv.add_subparsers(dest="server_cmd", required=True)
    su = ssub.add_parser(
        "setup", help="set up relay, publish, Kiri and Caddy from flags or from the server part of a file"
    )
    su.add_argument(
        "file", nargs="?", help="the fleet file (fleet.yaml); or the flags below instead of a file"
    )
    setupflags.add_arguments(su)
    su.add_argument("--json", action="store_true", help="machine-readable output")
    ck = ssub.add_parser("check", help="check that apps, the admin ports and users are kept apart")
    ck.add_argument("kind", nargs="?", default="all", choices=["all", "isolation", "admin", "users"])
    ck.add_argument(
        "--file", help="the fleet file this server was set up from (not needed after setup with flags)"
    )
    ck.add_argument("--json", action="store_true", help="machine-readable output")
    ssub.add_parser("confirm", help="keep the last firewall change (stops the timer that would put it back)")
    st = ssub.add_parser("status", help="what this server was set up with")
    st.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def _apply_run(args) -> int:
    import os

    from . import apply, helpertool, serversetup

    if os.geteuid() != 0:  # before anything is read
        raise Refused("orch fleet apply changes users and workspaces: run it as root (sudo), or add --plan.")
    ff = load(Path(args.file), _secret_check)
    if "workspaces" not in ff.server["roles"]:
        print("This server holds no workspaces (roles in the file).")
        return 0
    with runstate.lock():
        journal = runstate.Journal()
        steps = serversetup.Steps(journal, out=None if args.json else print)
        from . import firewall

        sysm = serversetup.RealSystem()
        private_ip = firewall.if_addr(sysm, ff.server["private_if"])
        apply.shared_orch(ff, sysm, steps)
        helpertool.install(ff.data["releases"].get("helper_tool"), sysm, steps)
        st = store.open_store(ff.data.get("store"))
        failed = apply.workspaces(ff, sysm, st, serversetup.Paths(), steps, private_ip=private_ip)
        if not failed:
            _after_run(st, steps)
        journal.finish(f"Fix it, then run again: orch fleet apply {args.file}" if failed else "")
    changed = [x for x in steps.lines if x["outcome"] == "changed"]
    if args.json:
        print(json.dumps({"ok": not failed, "failed": failed, "changed": len(changed), "steps": steps.lines},
                         indent=1))  # fmt: skip
    elif failed:
        print(f"Not finished: {', '.join(failed)}. The other workspaces are done.")
    else:
        print("Nothing to change." if not changed else f"Done: {len(changed)} step(s) changed.")
    return 1 if failed else 0


def _apply(args) -> int:
    if not args.plan:
        return _apply_run(args)
    ff = load(Path(args.file), _secret_check)
    changes = planmod.plan(ff, runstate.read_state())
    warn = store.open_store(ff.data.get("store")).warn
    if args.json:
        print(json.dumps({"ok": True, "install": ff.install, "plan": [c.as_json() for c in changes],
                          "warnings": [warn] if warn else []}, indent=1))  # fmt: skip
    else:
        for line in planmod.lines(ff, changes):
            print(line)
        if warn:
            print(f"Note: {warn}")
    return 0


REMOTE = "/opt/orch/fleet/current/venv/bin/python"


def _check(args) -> int:
    import os
    import socket

    from . import apply, fleetcheck, serversetup

    ff = load(Path(args.file), _secret_check)
    sysm = serversetup.RealSystem()
    rid = fleetcheck.check_run_id(args.run) if args.run else fleetcheck.run_id()
    if args.server:
        host = ff.server["relay"]["host"] if "relay" in ff.server else ff.server["publish"]["host"]
        public_ip = args.public_ip or socket.gethostbyname(host)
        lines = fleetcheck.outside(ff, sysm, public_ip)
        words = [REMOTE, "-P", "-m", "orch_fleet", "check", args.server_file, "--json", "--run", rid,
                 *(["--no-agent"] if args.no_agent else [])]  # fmt: skip
        # ssh hands its words to the server's shell: each one quoted
        r = sysm.run(["ssh", "-o", "BatchMode=yes", "--", args.server, "sudo", "-n",
                      *map(shlex.quote, words)], check=False)  # fmt: skip
        try:
            lines += json.loads(r.stdout)["checks"]
        except (ValueError, KeyError):
            lines.append(
                fleetcheck._line("server part over ssh", False, (r.stderr or r.stdout).strip()[-200:])
            )
        if fleetcheck.may_confirm(lines):
            c = sysm.run(["ssh", "-o", "BatchMode=yes", "--", args.server, "sudo", "-n", REMOTE, "-P", "-m",
                          "orch_fleet", "server", "confirm"], check=False)  # fmt: skip
            lines.append(fleetcheck._line("firewall confirmed", c.returncode == 0, c.stdout.strip()[:120]))
        report = Path.cwd() / f"fleet-check-{ff.install}-{rid}.json"
    else:
        if os.geteuid() != 0:
            raise Refused(
                "On the server, orch fleet check runs as root (sudo); from another machine add --server."
            )
        private_ip = firewall.if_addr(sysm, ff.server["private_if"])

        def as_user(w):
            return apply.AsUser(sysm, w["user"], f"/home/{w['user']}")

        lines = fleetcheck.inside(ff, sysm, store.open_store(ff.data.get("store")), as_user, private_ip, rid,
                                  not args.no_agent)  # fmt: skip
        report = runstate.ensure_dir() / f"fleet-check-{rid}.json"
    result = {"install": ff.install, "run": rid, **fleetcheck.summary(lines)}
    fd = os.open(report, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(result, indent=1) + "\n")
    if args.ticket:
        missed = _to_ticket(args.ticket, ff, rid, result, report, sysm)
        if missed:
            print(f"Not everything reached {args.ticket}: {missed}", file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        for x in lines:
            mark = {True: "ok  ", False: "FAIL", None: "--  "}[x["ok"]]
            print(f"{mark} {x['check']}: {x['line']}")
        print(f"{result['passed']} passed, {result['failed']} failed, {result['not_checked']} not checked. "
              f"Report: {report}")  # fmt: skip
    return 0 if result["ok"] else 1


def _to_ticket(ticket: str, ff, rid: str, result: dict, report: Path, sysm) -> str:
    """The report on the ticket, and one record per check on a task of its own."""
    import re

    r = sysm.run(["orch", "check", "add", ticket, f"Fleet check of {ff.install} ({rid})"], check=False)
    m = re.search(r"\[(c\d+)\]", r.stdout)
    if not m:
        raise Refused(f"Could not add a task on {ticket}: {(r.stderr or r.stdout).strip()[:200]}")
    failed = 0
    for x in result["checks"]:
        r = sysm.run(["orch", "check", "record", ticket, m.group(1), "--cmd", f"{x['check']}: {x['line']}"[:300],
                      "--exit", "0" if x["ok"] is not False else "1"], check=False)  # fmt: skip
        failed += r.returncode != 0
    # last: the whole run, so the task reads as failed when any check failed (orch shows a task by its last record)
    total = f"fleet check {rid}: {result['passed']} passed, {result['failed']} failed, {result['not_checked']} not checked"
    r = sysm.run(["orch", "check", "record", ticket, m.group(1), "--cmd", total,
                  "--exit", "0" if result["ok"] else "1"], check=False)  # fmt: skip
    failed += r.returncode != 0
    a = sysm.run(
        ["orch", "ticket", "attach", ticket, "--name", report.name], stdin=report.read_text(), check=False
    )
    return ", ".join(filter(None, [f"{failed} checks not recorded" if failed else "",
                                   "the report not attached" if a.returncode else ""]))  # fmt: skip


def _after_run(st, steps, last: bool = True) -> None:
    """Every run says when secrets sit on the same server; the last run of the first boot that finished forgets
    the bootstrap sign-in (server setup is not the last when apply follows: apply reads the model keys)."""
    if st.warn:
        steps("store", "ok", st.warn)
    boot = getattr(st, "bootstrap", None)
    if boot is not None and last:
        gone = boot.forget()
        if gone:
            steps("bootstrap file", "changed", "deleted: " + ", ".join(gone))


def _setup_input(args):
    """What to set up, from the file or the flags (never both), and the line that runs it again."""
    from . import serversetup

    flags = setupflags.given(args)
    if args.file:
        if flags:
            raise Refused(f"Give a fleet file or flags, not both: the file already says what {', '.join(flags)} "
                          "would say.")  # fmt: skip
        return load(Path(args.file), _secret_check), f"orch fleet server setup {args.file}"
    if not flags:
        raise Refused("Say what to set up: a fleet file (orch server setup <fleet.yaml>), or flags: "
                      + setupflags.HOWTO)  # fmt: skip
    sysm = serversetup.RealSystem()
    return setupflags.build(args, sysm, _secret_check, serversetup.status), setupflags.command(args)


def _server(args) -> int:
    from . import serversetup

    if args.server_cmd == "check":
        from . import checks, firewall

        if not args.file and serversetup.status().get("from") != "flags":
            raise Refused("Name the fleet file this server was set up from: --file <fleet.yaml>")
        ff = load(Path(args.file or setupflags.saved_file()), _secret_check)
        sysm = serversetup.RealSystem()
        kinds = list(checks.KINDS) if args.kind == "all" else [args.kind]
        found = checks.run(ff, sysm, firewall.if_addr(sysm, ff.server["private_if"]), kinds)
        ok = all(x["ok"] for x in found)
        if args.json:
            print(json.dumps({"ok": ok, "checks": found}, indent=1))
        else:
            for x in found:
                print(f"{'ok  ' if x['ok'] else 'FAIL'} {x['check']}: {x['line']}")
        return 0 if ok else 1
    if args.server_cmd == "confirm":
        from . import firewall

        done = firewall.confirm(serversetup.RealSystem(), serversetup.Paths())
        if (runstate.state_dir() / "firewall-rolled-back").exists():  # the timer was first, maybe just now
            print("Too late: the old firewall is already back. Run orch fleet server setup again.")
            return 1
        print("The firewall change stays." if done == "changed" else "Nothing waits for a confirm.")
        return 0
    if args.server_cmd == "status":
        info = serversetup.status()
        if args.json:
            print(json.dumps(info, indent=1))
        elif not info["set_up"]:
            print("This server is not set up yet. Run: orch fleet server setup <fleet.yaml>, or with flags: "
                  + setupflags.HOWTO)  # fmt: skip
        else:
            print(f"Install {info['install']}, server {info['server']}: " + ", ".join(
                f"{r} {info['versions'][r]} at https://{info['hosts'][r]}" for r in info["roles"]))  # fmt: skip
        return 0
    ff, again = _setup_input(args)
    if serversetup.RealSystem().euid() != 0:  # before the state folder, which only root may make (ORCH-6542)
        raise Refused("orch server setup changes the whole server: run it as root (sudo).")
    with runstate.lock():
        journal = runstate.Journal()
        steps = serversetup.Steps(journal, out=None if args.json else print)
        st = store.open_store(ff.data.get("store"))
        try:
            lines = serversetup.setup(ff, serversetup.RealSystem(), st, steps=steps)
            _after_run(st, steps, last="workspaces" not in ff.server["roles"])
        except (Refused, store.StoreError) as e:
            # the refusal is the failed step: without it result.json said ok (end-to-end walk, ORCH-4486)
            journal.step("server setup", "failed", str(e)[:300])
            journal.finish(f"Fix it, then run again: {again}")
            if args.json:
                print(json.dumps({"ok": False, "refused": str(e), "steps": steps.lines}))
                return 2
            raise
        journal.finish("")
    changed = [x for x in lines if x["outcome"] == "changed"]
    if args.json:
        print(json.dumps({"ok": True, "changed": len(changed), "steps": lines}, indent=1))
    else:
        print("Nothing to change." if not changed else f"Done: {len(changed)} step(s) changed.")
    return 0


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def main(argv: list[str] | None = None) -> int:
    ap = _parser()
    args = ap.parse_args(argv)
    try:
        if args.cmd == "apply":
            return _apply(args)
        if args.cmd == "server":
            return _server(args)
        if args.cmd == "check":
            return _check(args)
    except (Refused, store.StoreError) as e:
        _hand(e, ap, argv)
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "refused": str(e)}))
        else:
            print(f"Refused: {e}", file=sys.stderr)
        return 2
    return 2
