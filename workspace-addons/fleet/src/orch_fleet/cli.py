"""orch fleet: apply, server setup|check|confirm|status (contract: contracts/addons/fleet/README.md).

apply --plan shows what a run would add, change or keep, from the saved state. apply (as root) makes the
workspaces of the file on this server: users, folders, orch, add-ons, model key and budget; relay, publish and
dashboards come with part 2.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import plan as planmod
from . import runstate, store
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
    p = argparse.ArgumentParser(
        prog="orch fleet", description="Set up a whole orch installation from one file."
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("apply", help="show (--plan) what the fleet file would change on this server")
    a.add_argument("file", help="the fleet file (fleet.yaml)")
    a.add_argument("--plan", action="store_true", help="only show what would change; change nothing")
    a.add_argument("--json", action="store_true", help="machine-readable output")
    sv = sub.add_parser("server", help="relay and publish on this server (run as root)")
    ssub = sv.add_subparsers(dest="server_cmd", required=True)
    su = ssub.add_parser(
        "setup", help="set up relay, publish, Kiri and Caddy from the server part of the file"
    )
    su.add_argument("file", help="the fleet file (fleet.yaml)")
    su.add_argument("--json", action="store_true", help="machine-readable output")
    ck = ssub.add_parser("check", help="check that apps, the admin ports and users are kept apart")
    ck.add_argument("kind", nargs="?", default="all", choices=["all", "isolation", "admin", "users"])
    ck.add_argument("--file", required=True, help="the fleet file this server was set up from")
    ck.add_argument("--json", action="store_true", help="machine-readable output")
    ssub.add_parser("confirm", help="keep the last firewall change (stops the timer that would put it back)")
    st = ssub.add_parser("status", help="what this server was set up with")
    st.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def _apply_run(args) -> int:
    import os

    from . import apply, serversetup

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
        failed = apply.workspaces(ff, sysm, store.open_store(ff.data.get("store")), serversetup.Paths(), steps,
                                  private_ip=private_ip)  # fmt: skip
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


def _server(args) -> int:
    from . import serversetup

    if args.server_cmd == "check":
        from . import checks, firewall

        ff = load(Path(args.file), _secret_check)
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
        print("The firewall change stays." if done == "changed" else "Nothing waits for a confirm.")
        return 0
    if args.server_cmd == "status":
        info = serversetup.status()
        if args.json:
            print(json.dumps(info, indent=1))
        elif not info["set_up"]:
            print("This server is not set up yet. Run: orch fleet server setup <fleet.yaml>")
        else:
            print(f"Install {info['install']}, server {info['server']}: " + ", ".join(
                f"{r} {info['versions'][r]} at https://{info['hosts'][r]}" for r in info["roles"]))  # fmt: skip
        return 0
    ff = load(Path(args.file), _secret_check)
    with runstate.lock():
        journal = runstate.Journal()
        steps = serversetup.Steps(journal, out=None if args.json else print)
        try:
            lines = serversetup.setup(ff, serversetup.RealSystem(), store.open_store(ff.data.get("store")),
                                      steps=steps)  # fmt: skip
        except (Refused, store.StoreError) as e:
            journal.finish(f"Fix it, then run again: orch fleet server setup {args.file}")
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


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.cmd == "apply":
            return _apply(args)
        if args.cmd == "server":
            return _server(args)
    except (Refused, store.StoreError) as e:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "refused": str(e)}))
        else:
            print(f"Refused: {e}", file=sys.stderr)
        return 2
    return 2
