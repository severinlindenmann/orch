"""`orch people`: the owner, and the phones that reach this workspace (ORCH-6954). People and phones are
managed on the relay; here the owner at this computer only cuts a phone off or lets it in again. A helper's
environment is refused. The dashboard's Settings, People runs the same commands."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from orch import history, nextstep, people, tickets
from orch.errors import Refused


def add_parsers(sub, common) -> None:
    # hidden from help: a person does this in Settings > People; helpers are refused
    p = sub.add_parser("people", parents=[common], help=argparse.SUPPRESS)
    ps = p.add_subparsers(dest="people_cmd", metavar="<command>")
    ps.add_parser("list", parents=[common], help="show the owner and the phones (the default)")
    q = ps.add_parser("cut", parents=[common], help="cut off one phone (a lost phone)")
    q.add_argument("phone", help="the phone's id (ph_...)")
    q.add_argument("--expect", type=int, help=argparse_hidden())
    q = ps.add_parser("let-in", parents=[common], help="let a phone that was cut off in again")
    q.add_argument("phone", help="the phone's id (ph_...)")
    q.add_argument("--expect", type=int, help=argparse_hidden())
    q = ps.add_parser("may-start", parents=[common], help=argparse_hidden())
    q.add_argument("ticket")


def argparse_hidden():
    import argparse

    return argparse.SUPPRESS


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def _list_text(v: dict) -> str:
    if v["state"] == "broken":
        return (
            "The list of cut off phones is damaged. Move the file .orch/local/people.json away, "
            "then cut off lost phones again."
        )
    rows = [f"Owner: {p['name']}" for p in v["people"]] or ["Only you work here. You are the owner."]
    for ph in v.get("phones") or []:
        if ph["cut"]:
            whose = "cut off"
        elif ph.get("no_right"):
            whose = "may do nothing here (change it on the relay admin page)"
        else:
            whose = f"{ph['relay']['name']} (from the relay)" if ph.get("relay") else "acts as you"
        gone = "" if ph["paired"] else ", not paired"
        rows.append(f"  {ph.get('kind') or 'phone'} {ph['name']}  [{ph['id']}]  {whose}{gone}")
    return "\n".join(rows)


def dispatch(args, root: Path) -> bool:
    if args.cmd != "people":
        return False
    cmd = getattr(args, "people_cmd", None) or "list"
    expect = getattr(args, "expect", None)
    by = tickets.acting_by(args)
    if cmd == "list":
        v = people.view(root)
        _out(args, v, _list_text(v))
        return True
    if cmd == "cut":
        d = people.cut(root, args.phone, expect=expect, by=by)
        off, stopped = _cut_off_now(root, [d["id"]])
        line = f"Cut off {d['id']}."
        line += (
            " It sees nothing more of this workspace."
            if d["id"] in off
            else " It may still see new questions until the relay is reached again."
        )
        if stopped:
            line += f" Stopped {len(stopped)} running helper{'s' if len(stopped) != 1 else ''}."
        _out(
            args,
            {"ok": True, "device": d, "relay_off": off, "stopped": stopped},
            line + " Also remove it on the relay admin page.",
        )
        return True
    if cmd == "let-in":
        d = people.let_in(root, args.phone, expect=expect, by=by)
        line = f"{d['id']} is let in again."
        if not people.paired_now(root, d["id"]):  # the cut took this workspace off its list on the relay
            line += " To reach this workspace, tick it for the phone on the relay admin page."
        _out(args, {"ok": True, "device": d}, line)
        return True
    if cmd == "may-start":  # the automation host, before the one run for a ticket a phone text made
        ok, why = people.ticket_may_start(root, args.ticket)
        _out(args, {"ok": ok, "why": why}, "yes" if ok else f"no: {why}")
        return True
    raise Refused(f"Unknown: orch people {cmd}")


def _cut_off_now(root: Path, phones: list[str]) -> tuple[list[str], list[str]]:
    """After a cut (ORCH-1162): the cut phones come off this workspace's list on the relay, and
    the helpers that could not be started now are stopped. Neither step ever undoes the cut."""
    from orch import runs_live

    return people.drop_cut_phones(root, phones), runs_live.stop_not_allowed(root, phones)
