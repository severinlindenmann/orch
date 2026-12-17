"""`orch addon add|remove|uninstall|list|check`."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

from orch import addongit, addonjob, addons, history, nextstep
from orch.errors import Refused


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def add_parsers(sub, common) -> None:
    a = sub.add_parser("addon", help="add-ons: add, remove, list").add_subparsers(dest="sub", required=True)
    x = a.add_parser("add", parents=[common], help="install add-ons and turn them on here")
    x.add_argument(
        "names",
        nargs="+",
        metavar="NAME|./FOLDER|LINK",
        help="built-in add-on names (several at once: one install), one local folder, or one git link "
        "(<link>[#<add-on>][@<branch, tag or commit>])",
    )
    x.add_argument("--yes", action="store_true", help="do not ask")
    x.add_argument("--preview", action="store_true", help="a git link: show its card, add nothing")
    x.add_argument("--expect", metavar="HASH", help=argparse.SUPPRESS)  # the card's content hash (dashboard)
    x.add_argument("--commit", metavar="SHA", help=argparse.SUPPRESS)  # exactly the version the card showed
    x.add_argument("--job", action="store_true", help=argparse.SUPPRESS)  # progress for the dashboard
    x.add_argument("--project-only", action="store_true", help=argparse.SUPPRESS)
    x = a.add_parser("remove", parents=[common], help="turn an add-on off in this workspace")
    x.add_argument("name")
    x.add_argument("--purge", action="store_true", help="also delete its data folder and settings")
    x = a.add_parser("uninstall", parents=[common], help="uninstall an add-on")
    x.add_argument("name")
    x = a.add_parser("list", parents=[common], help="the add-ons and whether each is on here")
    x.add_argument("--catalog", action="store_true", help=argparse.SUPPRESS)  # installation choices
    x = a.add_parser("outdated", parents=[common], help="add-ons from a link that have a newer version")
    x = a.add_parser("update", parents=[common], help="update an add-on from a link (shows what changes)")
    x.add_argument("name")
    x.add_argument("--yes", action="store_true", help="do not ask")
    x.add_argument("--preview", action="store_true", help="show what changes, update nothing")
    x.add_argument("--expect", metavar="HASH", help=argparse.SUPPRESS)
    x = a.add_parser("back", parents=[common], help="go back to the version before the last update")
    x.add_argument("name")
    x.add_argument("--yes", action="store_true", help="do not ask")
    x = a.add_parser("check", parents=[common], help="check an add-on against the add-on contract")
    x.add_argument(
        "name", metavar="NAME|./FOLDER", help="an installed or shipped add-on, or an add-on folder"
    )


def _add_one(args, root: Path, name: str) -> None:
    if not args.project_only and (addons._is_path(name) or name not in addons.CORE_ADDONS):
        addons.tool_env_change_ok()  # first, before any snapshot or hand-off: a click cannot fix this
    if addons._is_path(name) and not addons._local_add_ok():
        # code from a folder runs inside orch itself
        # Snapshot the folder NOW (request time): the card shows the path and a short content hash, the
        # proof's target is the full hash. The proven add installs from the snapshot with that hash and is
        # refused when the folder changed since (a content swap before the click).
        info = addons.prepare_local_add(root, Path(name))
        with addons.trusted_local_add(info["hash"]):
            addons.add(root, name, args.yes, args.project_only)
    else:
        addons.add(root, name, args.yes, args.project_only)


def _add_many(args, root: Path, names: list[str]) -> None:
    """Several built-in add-ons: ONE reinstall and ONE restart; what this run turned on is turned off again
    when it fails."""
    if args.project_only or any(addons._is_path(n) for n in names):
        raise Refused("Add an add-on from a folder on its own.")
    with addons.batch_install(root, names):
        for n in names:
            addons.add(root, n, args.yes)


def _card_lines(c: dict) -> str:
    return addongit.card_text(c, c.get("changes"))


def _add_link(args, root: Path, spec: str, update: bool = False, commit: str | None = None) -> None:
    """A git link (ORCH-4320): its card, then on yes its own environment, turned on here."""
    commit = commit or getattr(args, "commit", None)
    if args.preview:
        c = addongit.preview(spec, commit)
        _out(args, c, _card_lines(c))
        return
    # with --json stdout holds the one JSON answer only: the card and the steps' lines go to stderr
    with contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext():
        c = addongit.add(root, spec, yes=args.yes, expect=args.expect, update=update, commit=commit)
    word = "updated" if c.get("updated") else "added"
    _out(args, {"ok": True, **c}, f"{c['name']} is {word} and turned on in this workspace.")


def _add(args, root: Path) -> None:
    names = list(dict.fromkeys(args.names))
    if len(names) == 1 and addongit.is_link(names[0]):
        if args.job or args.project_only:
            raise Refused("Add an add-on from a link without --job.")
        _add_link(args, root, names[0])
        return
    if any(addongit.is_link(n) for n in names):
        raise Refused("Add an add-on from a link on its own.")
    if (
        len(names) == 1
        and not args.project_only
        and not addons.installed_here(names[0])
        and (listed := addongit.listed_source(root, names[0])) is not None
    ):  # a teammate added it from a link: the same commit, with the full card here
        if args.job:
            raise Refused("Add an add-on from a link without --job.")
        if args.yes and not args.expect and not args.preview:
            # a file of the workspace names this code: --yes alone is no yes to it; the card's hash is
            c = addongit.preview(*listed)
            err = Refused(
                f"{_card_lines(c)}\n\nThis workspace lists it. To add it, read the card above, then run: "
                f"orch addon add {names[0]} --yes --expect {c['hash']}"
            )
            err.confirm = True
            raise err
        _add_link(args, root, listed[0], commit=listed[1])
        return
    if args.preview or args.expect or args.commit:
        raise Refused("--preview and --expect are for an add-on from a git link.")
    if args.job:
        addonjob.attach(root, names)
    try:
        if len(names) == 1:
            _add_one(args, root, names[0])
        else:
            _add_many(args, root, names)
    except BaseException as e:
        if args.job:
            addonjob.fail(e)
        raise
    else:
        if args.job:
            addonjob.finish()
    finally:
        if args.job:
            addonjob.detach()
    if args.project_only:
        _out(args, {"ok": True}, f"{names[0]} is turned on in this workspace.")
    if not args.json and not args.project_only and len(names) == 1 and names[0] in ("relay", "publish"):
        if not nextstep.configured(root, names[0]):
            print("It is not connected yet.")
    if not args.json:
        from orch import harness

        if (w := harness.git_visible_warning(root)) is not None:
            print(w)


def _open_sessions(root: Path) -> list[tuple[str, str]]:
    """(name, the command that ends it) for every helper session open in this workspace now. Never raises."""
    out: list[tuple[str, str]] = []
    try:
        from orch import runs, runs_live

        for rec in runs_live.records(root):
            if rec.get("mode") != "live" or runs.state(rec) != "alive":
                continue
            name = runs_live._session_name(root, rec["ticket"])
            hidden = name != runs_live.ref(root, rec["ticket"])  # Chat, the Manager: no ticket to name
            out.append((name, "orch stop" if hidden else f"orch run stop {name}"))
    except Exception:  # noqa: BLE001
        return []
    return out


def dispatch(args, root: Path) -> bool:
    if args.cmd != "addon":
        return False
    sub = getattr(args, "sub", None)
    if sub == "list":
        rows = addons.listing(root, catalog=args.catalog)
        have = [r for r in rows if r["installed"]]
        avail = [r for r in rows if not r["installed"]]
        w = addons.name_width(r["name"] for r in rows)
        # ORCH-4319: where each add-on comes from (marketplace index): Built in / From orch / From a folder
        tw = 2 + max(
            len(v)
            for v in (
                *addons.TIER_LABELS.values(),
                "From a folder",
                *(f"From {r.get('from', '')}" for r in rows if r.get("source") == "git"),
            )
        )

        def where(r) -> str:
            if r.get("source") == "git":
                return f"From {r.get('from', 'a link')}"
            return addons.TIER_LABELS.get(r.get("tier"), "From a folder")

        text = "\n".join(
            f"  {r['name']:<{w}}{'on' if r['active'] else 'off':<6}{where(r):<{tw}}{r['description']}"
            for r in have
        )
        text = text or "No add-ons are installed. Turn one on with: orch addon add <name>"
        if avail:
            text += "\n\nAvailable (not installed yet; add one with: orch addon add <name>)\n" + "\n".join(
                f"  {r['name']:<{w}}{where(r):<{tw}}{r['description']}" for r in avail
            )
        _out(args, rows, text)
    elif sub == "check":
        from orch import addoncheck

        res = addoncheck.check(args.name)
        if not res["ok"]:
            args._exit = 1
        _out(args, res, addoncheck.text(res))
    elif sub == "add":
        _add(args, root)
    elif sub == "outdated":
        rows = addongit.outdated(root)
        text = "\n".join(
            f"  {r['name']}  {r['commit']} -> {r['new_commit']}  update: orch addon update {r['name']}"
            if "new_commit" in r
            else f"  {r['name']}  {r['error']}"
            for r in rows
        )
        _out(args, rows, text or "Every add-on from a link is up to date.")
    elif sub == "update":
        _add_link(args, root, addongit.update_spec(args.name), update=True)
    elif sub == "back":
        with contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext():
            c = addongit.back(root, args.name, yes=args.yes)
        _out(args, {"ok": True, **c}, f"{c['name']} went back to {c['version']} ({c['short']}).")
    elif sub == "remove":
        if args.name not in addons.listed(root) and addons.installed_here(args.name):
            # off here but still installed on this computer (e.g. an add-on orch no longer ships): the person
            # wants it gone, so uninstall it instead of refusing (ORCH-1369)
            addons.tool_env_change_ok()
            addons.uninstall(root, args.name)
            _out(args, {"ok": True, "uninstalled": True}, f"{args.name} is uninstalled.")
            return True
        addons.remove(root, args.name, args.purge)
        # ORCH-2299: a helper session that is open stays open when an add-on goes: say so, with the way out
        still = _open_sessions(root)
        _out(
            args,
            {"ok": True, **({"sessions_open": [n for n, _ in still]} if still else {})},
            f"{args.name} is turned off in this workspace."
            + (
                " A helper session stays open: " + ", ".join(f"{n} (end it: {cmd})" for n, cmd in still) + "."
                if still
                else ""
            ),
        )
    else:
        addons.tool_env_change_ok()
        addons.uninstall(root, args.name)
        _out(args, {"ok": True}, f"{args.name} is uninstalled.")
    return True
