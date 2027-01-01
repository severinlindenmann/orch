"""`orch monitor`: this computer's numbers, the rules and what they did (docs/monitor.md).

    orch monitor [now]                    one screen: the sentence, four numbers, disks, helpers, what needs a look
    orch monitor rules | rule list        every rule, its state and what it does
    orch monitor rule show|add|on|off|wide|remove ...
    orch monitor dry-run [<rule>]         what every rule (or one) would do right now; changes nothing
    orch monitor tick                     one look now, with the actions the rules allow
    orch monitor log [--rule R] [--ticket T]   what the rules did (the audit log)
    orch monitor history [--span 1h|1d|30d]
    orch monitor clean --list | clean <suggestion id|entry>
    orch monitor stop <suggestion id>
    orch monitor start|stop|status|run    the background loop (orch start runs it)
    orch monitor computers                other computers Monitor reads (ORCH-3578)
    orch monitor computer add <name> --ssh <host> | --winvm <clone> [--vm] [--production]
    orch monitor computer check|remove <name>
    view --json, needs --json, before-start --json, act <verb> --by X --json -- <target>   (for orch itself)

Every command takes --json and ends with the next step (R2.7). Refusals exit 2 with one plain sentence (R8.4).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from . import act, api, catalogue, charts, remote, rules, store, words
from .rules import RuleError

ACTOR_RE = re.compile("(?:human|" + "agent" + r"):[^\x00-\x1f]{1,64}")  # split: a pattern, not shown words
WHO_PERSON = "Only a person can do this. Ask them to run it, or to press the button on the Monitor card."


class Refused(Exception):
    pass


def find_workspace(start: Path) -> Path:
    env = os.environ.get("ORCH_ROOT")
    if env and (Path(env) / ".orch").is_dir():
        return Path(env)
    p = start.resolve()
    for q in (p, *p.parents):
        if (q / ".orch").is_dir():
            return q
    raise Refused("No orch workspace here. Run orch init first, or go to your workspace folder.")


# ---------------------------------------------------------------- who


def helper_run() -> bool:
    """Is this command run by a helper (inside an orch run or a helper tool), whatever --by says?"""
    if os.environ.get("ORCH_RUN") or os.environ.get("ORCH_AGENT"):
        return True
    try:
        from orch import tickets

        return bool(tickets.agent_tool())
    except Exception:  # noqa: BLE001 - no core to ask: the environment said no
        return False


def actor(explicit: str | None) -> str:
    if explicit:
        if not ACTOR_RE.fullmatch(explicit):
            raise Refused(f"'{explicit}' is not a valid name. Write --by as human:<name>.")
        if explicit.startswith("human:") and helper_run():
            return "agent:" + re.sub(r"[^A-Za-z0-9_.@-]", "_", os.environ.get("ORCH_AGENT") or "helper")[:64]
        return explicit
    if helper_run():
        return "agent:" + re.sub(r"[^A-Za-z0-9_.@-]", "_", os.environ.get("ORCH_AGENT") or "helper")[:64]
    try:
        import getpass

        from orch import personid

        return personid.login_actor(getpass.getuser())
    except Exception:  # noqa: BLE001
        return "human:user"


def is_person(who: str) -> bool:
    return who.startswith("human:") and not helper_run()


def own_ticket() -> str | None:
    t = os.environ.get("ORCH_TICKET")
    return t if t and rules.TID_RE.match(t) else None


# The cleans a helper may run itself (by hand or through its own rule); every other entry is the person's.
HELPER_CLEANS = ("test-homes", "pytest-temp", "vm-run-logs", "orch-data")


def helpers_own(r: dict) -> bool:
    """The rule belongs to the ticket of the helper run calling (never true without a ticket on both sides)."""
    mine = own_ticket()
    return bool(mine) and r.get("ticket") == mine


def own_run_only(r: dict) -> bool:
    """Owner pick C (ORCH-3562 q10, ORCH-3577): a rule that only touches what the calling helper's own run made acts at
    once: a stop of programs its own ticket's helper started (launch records), or one of the cleans a helper may run
    itself, on this computer, never allowed wider. Everything else is a wider rule: a try run and a person's yes."""
    if not helpers_own(r) or r.get("builtin") or r.get("wide") or r.get("computer", "this") != "this":
        return False
    if r.get("ends", "ticket_done") != "ticket_done":  # an own-run rule ends with its run's ticket
        return False
    w, do = r["watch"], r["then"]["do"]
    if do in rules.PROGRAM_ACTS:
        return w.get("started_by", "orch") == "orch" and w.get("ticket") == own_ticket()
    if do == "clean":
        return r["then"].get("entry") in HELPER_CLEANS
    return False


def held(r: dict) -> bool:
    """A rule that waits for the person: they turned it off, or it braked itself (acted too often)."""
    return str(r.get("off_by", "")).startswith("human:") or bool(r.get("braked"))


def ticket_held(root: Path, ticket: str | None) -> bool:
    """Does a rule of this ticket wait for the person? Then the ticket's new stop and clean rules wait too: a helper
    can not get round the person's off by adding the rule again (security review, ORCH-3577)."""
    return bool(ticket) and any(x.get("ticket") == ticket and held(x) for x in store.own_rules(root)[0])


def _own_run_mark(who: str) -> dict:
    return {"allowed_by": f"own run: {who} {api.iso(time.time())}"}


# ---------------------------------------------------------------- output


def emit(args, data, text: str) -> int:
    if getattr(args, "json", False):
        # one line: orch reads an add-on's answer from its last output line (start/stop, ORCH-4099)
        print(json.dumps(data, ensure_ascii=False))
    else:
        print(text)
    return 0


def _n(v, unit: str = "", nd: int = 0) -> str:
    return "?" if v is None else f"{v:.{nd}f}{unit}"


def now_text(doc: dict) -> str:
    c = doc["computers"][0]
    f = c["four"]
    full = f" (full in {f['days_to_full']:.1f} days)" if f.get("days_to_full") is not None else ""
    lines = [
        doc["sentence"],
        (
            f"  Processor {_n(f['cpu_pct'], '%')} · Memory {_n(f['memory_pct'], '%')} · "
            f"Disk {_n(f['disk_free_gb'], ' GB free')}{full} · Helpers {f['helpers']}"
        ),
    ]
    for d in c["disks"]:
        tag = " (orch)" if d.get("orch") else " (external)" if d.get("external") else ""
        lines.append(f"  {d['label']}{tag}: {d['free_gb']:.0f} of {d['total_gb']:.0f} GB free")
    for h in doc.get("helpers", [])[:5]:
        names = ", ".join(f"{p['name']} x{p['count']}" for p in h["programs"][:3])
        lines.append(f"  {h.get('key') or h['ticket']}: {h['count']} programs, {h['memory_gb']:.1f} GB ({names})")
    for a in doc.get("alerts", [])[:5]:
        hint = f"  ->  orch monitor {a['verb']} {a['proposal']}" if a.get("proposal") else ""
        lines.append(f"  ! {a.get('text') or a['title']}{hint}")
    for o in doc["computers"][1:]:
        lines.append("  " + computer_line(o))
    if not doc.get("live"):
        lines.append("  (Monitor's loop is not running: rules do not act. Start it: orch monitor start)")
    lines.append("Next: orch monitor rules  (what the rules watch)  ·  orch monitor log  (what they did)")
    return "\n".join(lines)


def computer_line(o: dict) -> str:
    """One line per other computer: its four numbers, or why it shows none."""
    tag = " (production)" if o.get("production") else ""
    if not o.get("up"):
        why = o.get("problem") or "not looked at yet"
        seen = f"; last seen {o['last_seen']}" if o.get("last_seen") else ""
        return f"{o['name']}{tag}: no numbers: {why}{seen}"
    f = o["four"]
    disks = ", ".join(f"{d['label']} {d['free_gb']:.0f} GB free" for d in o.get("disks", [])[:6])
    return f"{o['name']}{tag}: Processor {_n(f['cpu_pct'], '%')} · Memory {_n(f['memory_pct'], '%')}" + (
        f" · {disks}" if disks else ""
    )


# ---------------------------------------------------------------- other computers (ORCH-3578)


def cmd_computers(args, root: Path) -> int:
    seen = {o["name"]: o for o in api.status(root)["computers"][1:]}  # as the loop saw them, at its last look
    looks, now = remote.saved(root), time.time()
    # one added since then has its first look saved by `computer add`; one removed since then is left out
    others = [seen.get(c["name"]) or remote.doc_entry(c, looks.get(c["name"]), [], now) for c in remote.load(root)[0]]
    if not others:
        return emit(
            args,
            {"computers": []},
            "Monitor reads no other computer yet. Add one: orch monitor computer add <name> --ssh <host>",
        )
    lines = [computer_line(o) for o in others]
    lines.append("Next: orch monitor computer check <name>  (one look now)")
    return emit(args, {"computers": others}, "\n".join(lines))


def cmd_computer(args, root: Path) -> int:
    name = args.name
    if not name:
        raise Refused("Name the computer: orch monitor computer <add|check|remove> <name>")
    if args.sub == "add":
        if bool(args.ssh) == bool(args.winvm):
            raise Refused("Say how Monitor reaches it: --ssh <host from your ssh config> or --winvm <clone>.")
        raw = {
            "name": name,
            "reach": f"ssh:{args.ssh}" if args.ssh else f"winvm:{args.winvm}",
            "production": bool(args.production),
            **({"kind": "vm"} if args.vm else {}),
        }
        try:
            c = remote.add(root, raw)
        except ValueError as e:
            raise Refused(str(e)) from None
        store.audit(
            root, {"do": "added", "computer": c["name"], "reach": c["reach"].split(":")[0], "by": actor(args.by)}
        )
        look = remote.probe(c)
        remote.save_looks(root, {**remote.saved(root), c["name"]: _seen(look)})
        text = f"Added {c['name']} ({c['reach']}{', production: rules only warn' if c['production'] else ''}). "
        text += _look_words(look)
        return emit(args, {"computer": c, "look": _look_json(look)}, text + "\nNext: orch monitor")
    have, _ = remote.load(root)
    c = next((x for x in have if x["name"] == name), None)
    if c is None:
        raise Refused(f"Monitor reads no computer {name}. See them: orch monitor computers")
    if args.sub == "remove":
        try:
            remote.remove(root, name)
        except ValueError as e:
            raise Refused(str(e)) from None
        looks = remote.saved(root)
        looks.pop(name, None)
        remote.save_looks(root, looks)
        store.audit(root, {"do": "removed", "computer": name, "by": actor(args.by)})
        return emit(args, {"removed": name}, f"Monitor no longer reads {name}. Next: orch monitor computers")
    look = remote.probe(c)
    remote.save_looks(root, {**remote.saved(root), name: _seen(look, remote.saved(root).get(name))})
    return emit(args, {"computer": c, "look": _look_json(look)}, _look_words(look) + "\nNext: orch monitor")


def _seen(look: dict, prev: dict | None = None) -> dict:
    if look.get("state") == "up":
        return {**look, "last_seen": look["at"]}
    return {**look, **({"last_seen": prev["last_seen"]} if (prev or {}).get("last_seen") else {})}


def _look_json(look: dict) -> dict:
    return remote.look_to_dict(look)


def _look_words(look: dict) -> str:
    if look.get("state") == "up":
        s = look["sample"]
        disks = ", ".join(f"{d.label} {d.free_gb:.0f} GB free" for d in s.disks[:6]) or "no disks"
        return f"It answers: processor {_n(s.cpu_pct, '%')}, memory {_n(s.memory_pct, '%')}, {disks}."
    if look.get("state") == "stopped":
        return f"{look.get('error')} Monitor reads it while it runs."
    why = str(look.get("error") or "").strip()
    why += "" if why.endswith((".", "!", "?")) else "."
    return (
        f"It does not answer: {why} Check that `ssh <host>` works without a password prompt "
        "(key in your ssh-agent, host key known)."
    )


# ---------------------------------------------------------------- rules


def rule_line(r: dict) -> str:
    st = {"on": "on", "off": "off", "trying": "try run"}[r["state"]]
    return f"  {r['id']:<22} {st:<8} {r['title']}\n      {words.rule_sentence(r) or rules.describe(r)}"


def cmd_rules(args, root: Path) -> int:
    doc = api.rules_doc(root)
    lines = [rule_line(r) for r in doc["rules"]] + [f"  Not used: {p}" for p in doc["problems"]]
    lines.append("Next: orch monitor rule show <id>  ·  orch monitor dry-run  ·  orch monitor rule add --help")
    return emit(args, doc, "Monitor rules:\n" + "\n".join(lines))


def _get_rule(root: Path, rid: str) -> dict:
    r = store.find_rule(root, rid)
    if r is None:
        raise Refused(f"There is no rule {rid}. See the rules: orch monitor rules")
    return r


def cmd_rule(args, root: Path) -> int:
    sub = args.sub
    if sub == "list":
        return cmd_rules(args, root)
    who = actor(args.by)
    if sub == "add":
        return rule_add(args, root, who)
    r = _get_rule(root, args.id)
    if sub == "show":
        doc = next(x for x in api.rules_doc(root)["rules"] if x["id"] == r["id"])
        last = doc.get("last_try")
        tail = f"\n  Last try run: would {r['then']['do']} {last.get('count')} ({last.get('at')})" if last else ""
        return emit(args, doc, rule_line(r) + tail + f"\nNext: orch monitor log --rule {r['id']}")
    if sub == "remove":
        if r.get("builtin"):
            raise Refused("A built-in rule can not be removed; switch it off: orch monitor rule off " + r["id"])
        if not is_person(who) and not helpers_own(r):
            raise Refused(WHO_PERSON)
        if not is_person(who) and held(r):
            raise Refused(
                f"Rule {r['id']} waits for the person (they turned it off, or it acted too often). {WHO_PERSON}"
            )
        _not_the_persons(root, r, who)
        store.remove_rule(root, r["id"])
        from . import trycard

        trycard.withdraw(root, store.state(root)["rules"].get(r["id"]))
        store.audit(root, {"rule": r["id"], "do": "removed", "by": who, "title": r.get("title")})
        return emit(args, {"removed": r["id"]}, f"Removed rule {r['id']}. Next: orch monitor rules")
    if sub == "off":
        if not is_person(who) and (r.get("builtin") or not helpers_own(r)):
            raise Refused(WHO_PERSON)
        _not_the_persons(root, r, who)
        # a person's off holds: the helper can not switch it back on (ORCH-3577)
        act.set_state(root, r, "off", {"off_by": who} if is_person(who) and not r.get("builtin") else None)
        store.audit(root, {"rule": r["id"], "do": "off", "by": who})
        return emit(
            args, {"id": r["id"], "state": "off"}, f"Rule {r['id']} is off. Turn it on: orch monitor rule on {r['id']}"
        )
    if sub == "on":
        return rule_on(args, root, r, who)
    if sub == "wide":
        if not is_person(who):
            raise Refused(WHO_PERSON)
        if rules.kind_of(r["watch"]) != "programs" or r.get("builtin"):
            raise Refused("Only an added program rule can be allowed wider.")
        # any program: also not only the one ticket's that a helper's stop rule watches by default
        watch = {k: v for k, v in r["watch"].items() if k != "ticket"}
        nr = {**r, "wide": True, "watch": {**watch, "started_by": "anyone"}, "state": "trying"}
        nr = rules.validate(nr)
        store.save_rule(root, nr)
        store.audit(root, {"rule": r["id"], "do": "wide", "by": who})
        return emit(
            args,
            nr,
            f"Rule {r['id']} now matches any program, not only helpers'. It starts as a try run. "
            f"Turn it on after a look: orch monitor rule on {r['id']}",
        )
    raise Refused("Use: orch monitor rule list|show|add|on|off|wide|remove")


def _not_the_persons(root: Path, r: dict, who: str) -> None:
    """A helper does not give speed back by ending a rule the person turned on (ORCH-6863)."""
    from . import lower

    if not is_person(who) and lower.persons(store.state(root), r):
        raise Refused(f"Rule {r['id']} slows programs down on the person's yes. {WHO_PERSON}")


def rule_on(args, root: Path, r: dict, who: str) -> int:
    if is_person(who):
        extra = {"allowed_by": f"{who} {api.iso(time.time())}"}
        if not r.get("builtin"):
            extra["allowed_hash"] = rules.content_hash(r)
        if not r.get("builtin"):
            r = {k: v for k, v in r.items() if k not in ("off_by", "braked")}
        act.set_state(root, r, "on", extra if not r.get("builtin") else {"allowed_by": extra["allowed_by"]})
    else:
        # option C (owner q10): a helper may turn on its own run's rule; nothing wider (ORCH-3577)
        if r.get("builtin") or not helpers_own(r) or r.get("wide") or r["watch"].get("started_by", "orch") != "orch":
            raise Refused(WHO_PERSON)
        _not_the_persons(root, r, who)
        if str(r.get("off_by", "")).startswith("human:"):
            raise Refused(f"The person turned rule {r['id']} off. Only they turn it on again.")
        if not held(r) and r.get("state") != "on" and ticket_held(root, r.get("ticket")):
            raise Refused(f"Another rule of this ticket waits for the person. {WHO_PERSON}")
        if r.get("braked"):
            raise Refused(
                f"Rule {r['id']} acted too often and went back to a try run. Only the person turns it on again."
            )
        # ORCH-3990: its own run's programs only, and only the cleans a helper may run by hand
        if r["then"]["do"] in rules.PROGRAM_ACTS and r["watch"].get("ticket") != own_ticket():
            raise Refused(
                f"Rule {r['id']} would {r['then']['do']} other tickets' programs too. Add one without --any-ticket, "
                "or ask the person to turn this one on (its try run puts a card on your ticket)."
            )
        if r["then"]["do"] in rules.ACTS and not own_run_only(r):
            raise Refused(WHO_PERSON)
        act.set_state(root, r, "on", {**_own_run_mark(who), "allowed_hash": rules.content_hash(r)})
    store.audit(root, {"rule": r["id"], "do": "on", "by": who})
    return emit(
        args,
        {"id": r["id"], "state": "on"},
        f"Rule {r['id']} is on. See what it does: orch monitor log --rule {r['id']}",
    )


def rule_add(args, root: Path, who: str) -> int:
    try:
        watch = rules.parse_watch(args.watch or "")
        when = rules.parse_when(args.when or "")
    except RuleError as e:
        raise Refused(str(e)) from None
    if args.started_by and "programs" in watch:
        watch["started_by"] = args.started_by
    if args.then == "lower" or args.offer == "lower":
        from . import lower

        if lower.cannot():
            raise Refused(lower.cannot())
    then: dict = {"do": args.then}
    if args.offer:
        then["offer"] = args.offer
    if args.pick:
        then["pick"] = args.pick
    if args.keep is not None:
        then["keep"] = args.keep
    if args.entry:
        then["entry"] = args.entry
    ticket = args.ticket or (own_ticket() if not is_person(who) else None)
    if ticket:
        try:
            from orch import tickets

            ticket = tickets.resolve(root, ticket)
        except Exception:  # noqa: BLE001
            raise Refused(f"There is no ticket {ticket}. See your tickets: orch ticket list") from None
    # ORCH-3990: the resolved id (t_...), also for the own ticket a helper gets by default. A helper's stop rule
    # watches its own run's programs unless it asks for more (--any-ticket: then a try run and a person's yes).
    helper_stop = not is_person(who) and args.then in rules.PROGRAM_ACTS and not args.any_ticket
    if ticket and "programs" in watch and (args.only_ticket or helper_stop):
        watch["ticket"] = ticket
    raw = {
        "schema": rules.SCHEMA,
        "id": rules.new_id(),
        "title": args.title
        or f"{args.then} when {when['metric']} is {'over' if 'over' in when else 'under'} "
        f"{when.get('over', when.get('under'))}",
        "computer": args.computer or "this",
        "watch": watch,
        "when": when,
        "then": then,
        "made_by": who,
        "created_at": api.iso(time.time()),
    }
    if args.tell:
        raw["tell"] = args.tell
    if ticket:
        raw["ticket"] = ticket
    if args.ends:
        raw["ends"] = args.ends
    if args.per_hour is not None:  # 0 is refused in plain words, not taken as "not given"
        raw["limits"] = {"per_hour": args.per_hour}
    try:
        r = rules.validate(raw)
    except RuleError as e:
        raise Refused(str(e)) from None
    own = (
        r["then"]["do"] in rules.ACTS
        and not is_person(who)
        and own_run_only(r)
        and not ticket_held(root, r.get("ticket"))
    )
    if own:  # owner pick C: the helper's own run's things, inside the guard rails, at once; told on the ticket
        r["state"] = "on"
        r.update(_own_run_mark(who))
        r["allowed_hash"] = rules.content_hash(r)
    elif r["then"]["do"] in rules.ACTS:
        r["state"] = "trying"  # a wider rule (or a person's): a try run first
    store.save_rule(root, r)
    store.audit(root, {"rule": r["id"], "do": "added", "by": who, "ticket": ticket, "state": r["state"]})
    per = r["limits"]["per_hour"]
    if own:
        nxt = (
            f"It is on for your own run: at most {per} times an hour, each one written on your ticket. "
            f"What it would do now: orch monitor dry-run {r['id']}"
        )
    elif r["state"] == "trying" and not is_person(who) and ticket:
        nxt = (
            f"It reaches beyond your own run, so it starts as a try run: it only records what it would do, then a "
            f"card on your ticket asks the person to turn it on. See it now: orch monitor dry-run {r['id']}"
        )
    elif r["state"] == "trying":
        nxt = f"It starts as a try run: orch monitor dry-run {r['id']}, then orch monitor rule on {r['id']}"
    else:
        nxt = f"It is on. See it: orch monitor rule show {r['id']}"
    return emit(args, r, f"Added rule {r['id']}: {words.rule_sentence(r) or rules.describe(r)}\n{nxt}")


def cmd_dry_run(args, root: Path) -> int:
    """What each rule would do now if its threshold counted at once ('for' ignored). Stops, cleans and tells
    nothing; for one named rule it notes the try run."""
    from . import config, loop, owned, sample, targets

    smp = sample.take()
    st = store.state(root)
    runs_now = owned.live_runs(root)
    ow = owned.update(st["owned"], runs_now, smp.procs, smp.t)
    od = sample.orch_disk(root, smp.disks)
    folders = loop.measure_folders(root, loop.Memory(), smp.t, force=True)
    cfg, _ = config.read(root)
    ctx = targets.Ctx(
        sample=smp,
        now=smp.t,
        owned=ow,
        helper_pids={p for r in runs_now for p in r["roots"]},
        helpers=len(runs_now),
        folders=folders,
        history=store.series(root, targets.TREND_WINDOW_S),
        orch_disk=od.id if od else None,
        services=loop.services_now(cfg, smp),
        computers=remote.load(root)[0],
        looks=remote.recent(root, smp.t),  # the loop's last looks: a dry run never reaches out over the network
    )
    from .judge import met_all, readings

    out = []
    acts: dict[str, dict] = {}  # over all hit targets of the named rule: the programs it would stop or slow down
    cleans: dict | None = None  # ... or the folders it would remove
    all_rules, _ = store.all_rules(root)
    for r in all_rules:
        if args.id and r["id"] != args.id:
            continue
        for tg in targets.build(r, ctx):
            v, second = readings(r["when"], tg["values"])
            hit = met_all(r["when"], v, second)
            would = None
            if hit:
                if r["then"]["do"] in rules.PROGRAM_ACTS:
                    do = r["then"]["do"]
                    # the same programs as a go of the loop
                    vs = act.would_stop(r, tg, st) if do == "stop" else act._may_lower(r, tg.get("members") or [])
                    would = {do: [{"pid": m["pid"], "name": m["name"], "ticket": m.get("ticket")} for m in vs]}
                    acts.update({f"{m['pid']}:{m.get('start')}": m for m in vs})
                elif r["then"]["do"] == "clean":
                    cands = catalogue.find(r["then"]["entry"], root, now=smp.t, cwds=catalogue.process_dirs())
                    would = {
                        "clean": [c.path for c in cands][:50],
                        "gb": round(sum(c.size_bytes for c in cands) / catalogue.GB, 2),
                    }
                    cleans = act._what_clean(r["then"]["entry"], cands)
                else:
                    would = {r["then"]["do"]: True}
            out.append(
                {"rule": r["id"], "state": r["state"], "target": tg["key"], "value": v, "hit": hit, "would": would}
            )
    if args.id and not any(r["id"] == args.id for r in all_rules):
        raise Refused(f"There is no rule {args.id}. See the rules: orch monitor rules")
    r_named = next((r for r in all_rules if r["id"] == args.id), None)
    # What the try-run card tells the person (trycard._would) comes from here: the same names, number and memory (or
    # folders and size) as a try run of the loop, and no try run when nothing would be stopped or removed (ORCH-5537).
    do = r_named["then"]["do"] if r_named else None
    if do in rules.PROGRAM_ACTS:
        tried = act._what_stop(list(acts.values()))
    elif do == "clean":
        tried = cleans or {"count": 0}
    else:
        tried = {"count": sum(1 for x in out if x["hit"])}
    if args.id and r_named and tried["count"]:
        # a dry run someone looked at counts as the rule's try run (the only thing this command writes)
        from . import trycard

        with _state_locked(root):
            st2 = store.state(root)
            rs = st2["rules"].setdefault(args.id, {})
            trycard.count_try(rs, r_named, smp.t)
            rs["last_try"] = {"at": smp.t, **tried, "dry_run": True}
            store.save_state(root, st2)
    lines = []
    for x in out:
        if x["hit"]:
            w = x["would"]
            what = (
                f"{k} {len(w[k])}: " + ", ".join(m["name"] for m in w[k][:5])
                if (k := next(iter(w))) in rules.PROGRAM_ACTS and w[k]
                else f"{k} nothing"
                if k in rules.PROGRAM_ACTS
                else f"clean {len(w['clean'])} ({w['gb']} GB)"
                if "clean" in w
                else next(iter(w))
            )
            lines.append(f"  {x['rule']} ({x['state']}) on {x['target']}: {x['value']} -> would {what}")
    text = "\n".join(lines) if lines else "  No rule would act right now."
    return emit(args, {"dry_run": out}, f"Dry run (nothing was changed):\n{text}\nNext: orch monitor rules")


def cmd_log(args, root: Path) -> int:
    doc = api.actions_doc(root, args.limit, args.rule, args.ticket)
    lines = []
    for a in doc["actions"]:
        bits = [a.get("at", "?"), a.get("rule", ""), a.get("do", "")]
        if a.get("try"):
            bits.append(f"try run: would act on {a.get('count')}")
        for k in ("stopped", "cleaned", "freed_gb", "skipped", "by"):
            if a.get(k) not in (None, "", 0):
                bits.append(f"{k} {a[k]}")
        lines.append("  " + " · ".join(str(b) for b in bits if b))
    return emit(
        args,
        doc,
        ("What Monitor did:\n" + "\n".join(lines) if lines else "Monitor did nothing yet.")
        + "\nNext: orch monitor rules",
    )


def cmd_history(args, root: Path) -> int:
    doc = api.history_doc(root, args.span)
    pts = doc["points"]
    text = f"{len(pts)} points over {args.span}."
    if pts:
        last = pts[-1]
        text += (
            f" Last: processor {_n(last.get('cpu'), '%')}, memory {_n(last.get('mem'), '%')}, "
            f"disk {_n(last.get('disk_free_gb'), ' GB free')}."
        )
    return emit(args, doc, text + "\nNext: orch monitor")


# ---------------------------------------------------------------- stop / clean


def cmd_stop_or_clean(args, root: Path, verb: str, target: str, who: str) -> int:
    if verb == "clean" and target in catalogue.ENTRIES:
        if not is_person(who) and target not in HELPER_CLEANS:
            raise Refused(WHO_PERSON)
        if act.paused(root):
            raise Refused("Automation is paused here (orch pause); nothing is cleaned. Turn it back on: orch resume")
        cands = catalogue.find(target, root, cwds=catalogue.process_dirs())
        with store.action_lock(root) as got:
            if not got:
                raise Refused("Another Monitor action runs right now. Try again in a moment.")
            results = catalogue.clean(target, cands, root)
        res = {
            "do": "clean",
            "entry": target,
            "cleaned": sum(1 for r in results if r["ok"]),
            "freed_gb": round(sum(r["freed_gb"] for r in results), 2),
        }
        store.audit(root, {"do": "clean", "entry": target, "by": who, **res})
        return emit(args, res, f"Cleaned {res['cleaned']} ({res['freed_gb']} GB). Next: orch monitor")
    with _state_locked(root):
        return _run_proposal(args, root, verb, target, who)


@contextlib.contextmanager
def _state_locked(root: Path):
    """state.json read-change-save under the lock the loop's tick takes too (ORCH-3825)."""
    with store.state_lock(root) as got:
        if not got:
            raise Refused("Monitor is busy saving what it saw. Try again in a moment.")
        yield


def _run_proposal(args, root: Path, verb: str, target: str, who: str) -> int:
    st = store.state(root)  # read again under the lock: the loop may have saved since
    prop = st["proposals"].get(target)
    if not prop or prop["verb"] != verb:
        raise Refused(f"There is no Monitor suggestion {target} to {verb}. See what is open: orch monitor")
    if not is_person(who):
        mine = own_ticket()
        if verb not in rules.PROGRAM_ACTS or not mine or any(m.get("ticket") != mine for m in prop.get("members", [])):
            raise Refused(WHO_PERSON + " (A helper may stop or slow down only programs its own run started.)")
    from . import owned, sample

    smp = sample.take()
    if verb == "stop" and not smp.procs_ok:  # unknown is not "they ended": the suggestion stays open
        raise Refused(
            "The list of running programs could not be read just now, so nothing was stopped. "
            f"Try again in a moment: orch monitor stop {target}"
        )
    runs_now = owned.live_runs(root)
    helper_pids = {p for r in runs_now for p in r["roots"]} | owned.ancestors(os.getpid(), smp.procs)
    try:
        res = act.run_proposal(root, target, who, st, smp.procs, helper_pids, time.time())
    except (LookupError, PermissionError, RuntimeError) as e:
        raise Refused(str(e)) from None
    store.save_state(root, st)
    word = (
        f"Stopped {res.get('stopped', 0)} program(s)"
        if verb == "stop"
        else f"Slowed down {res.get('count', 0)} program(s)"
        if verb == "lower"
        else f"Cleaned {res.get('cleaned', 0)} ({res.get('freed_gb', 0)} GB)"
    )
    return emit(args, res, f"{word}. Next: orch monitor log")


def cmd_raise(args, root: Path, target: str, who: str) -> int:
    """Full speed again for what Monitor slowed down: one ticket's programs, the ones without a ticket, or all."""
    from . import lower, sample

    ticket = None
    if target not in ("all", "other"):
        try:
            from orch import tickets

            ticket = tickets.resolve(root, target)
        except Exception:  # noqa: BLE001
            raise Refused(f"There is no ticket {target}. Use a ticket, other or all.") from None
    if not is_person(who) and (ticket is None or ticket != own_ticket()):
        raise Refused(WHO_PERSON + " (A helper may do this only for programs its own run started.)")
    with _state_locked(root):
        st = store.state(root)
        done = lower.by_hand(root, st, ticket, target == "all", sample.take(), who)
        store.save_state(root, st)
        left = ticket is not None and any(r.get("ticket") == ticket for r in st["lowered"].values())
    if not done and left and not is_person(who):
        raise Refused("The person's rule or click slowed these programs down. " + WHO_PERSON)
    text = f"{len(done)} program(s) run at full speed again." if done else "Nothing is slowed down there."
    return emit(args, {"do": "raise", **lower.what(done)}, f"{text} Next: orch monitor")


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _mb(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB" if n >= 100_000 else f"{n / 1000:.0f} KB"


def cmd_doctor(args, root: Path) -> int:
    """Why Monitor looks wrong: is the loop running, the last look that failed, and how big its files are."""
    from orch import runfiles

    from . import service

    st = store.state(root)
    err = st.get("last_error") if isinstance(st.get("last_error"), dict) else None
    pid = service.running_pid(root)
    try:
        log = runfiles.run_dir(root, "monitor") / "monitor.log"
    except RuntimeError:
        log = None
    base = store.base(root)
    sizes = {
        "log": _size(log) if log else 0,
        "audit": _size(base / "actions.jsonl") + _size(base / "actions.1.jsonl"),
        "state": _size(base / "state.json"),
    }
    last_ok = st.get("checked_at")
    data = {
        "running": bool(pid),
        **({"pid": pid} if pid else {}),
        "last_look_at": api.iso(last_ok),
        "last_error": {"at": api.iso(err.get("at")), "error": str(err.get("error", ""))} if err else None,
        "log_bytes": sizes["log"],
        "audit_bytes": sizes["audit"],
        "state_bytes": sizes["state"],
    }
    lines = ["Monitor's loop is running." if pid else "Monitor's loop is not running. Start it: orch monitor start"]
    lines.append(f"Last look: {data['last_look_at'] or 'none yet'}.")
    if err:
        newer = isinstance(last_ok, (int, float)) and isinstance(err.get("at"), (int, float)) and last_ok > err["at"]
        lines.append(
            f"Last error ({data['last_error']['at']}): {data['last_error']['error']}"
            + (" Looks work again since." if newer else "")
        )
    else:
        lines.append("No look has failed.")
    lines.append(
        f"Log {_mb(sizes['log'])}, actions {_mb(sizes['audit'])}, state {_mb(sizes['state'])}"
        + (" (log: .orch/run/monitor/monitor.log)." if log else ".")
    )
    nxt = "orch monitor tick (one look by hand)" if err else "orch monitor"
    return emit(args, data, "\n".join(lines) + f"\nNext: {nxt}")


def cmd_clean_list(args, root: Path) -> int:
    out = []
    for e, label in catalogue.ALL.items():
        m = catalogue.measure(e, root)
        out.append({"entry": e, "label": label, "cleanable": e in catalogue.ENTRIES, **m})
    lines = [f"  {x['entry']:<24} {x['size_gb']:>7.2f} GB  {x['count']} can go  {x['label']}" for x in out]
    return emit(
        args,
        {"entries": out},
        "What Monitor knows (only these can ever be cleaned):\n"
        + "\n".join(lines)
        + "\nNext: orch monitor clean <entry>  (a person; helpers: test-homes, pytest-temp, vm-run-logs)",
    )


# ---------------------------------------------------------------- orch's own calls: view, needs, before-start, act


def _hash(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:12]


VERB_WORDS = {"stop": "Stop them", "lower": "Slow down", "clean": "Clean up"}


def _is_down(alert: dict) -> bool:
    """Is this alert about another computer that gives no answer? (one saved before ORCH-4922 names no metric)"""
    if not str(alert.get("target", "")).startswith("computer:") or alert.get("target") == "computer:this":
        return False
    return alert.get("metric") == "down" or alert.get("rule") == "b-others-down"


def _down_row(alert: dict, computers: dict) -> dict:
    """The Home row of a computer that does not answer (ORCH-4922): its name and since when, a line of its own."""
    name = alert["target"].partition(":")[2]
    return {
        "id": f"monitor:no-answer-{name}",
        "source": "monitor",
        "kind": "monitor:no-answer",
        "ticket": None,
        "title": f"{name} does not answer",
        "text": f"{name} does not answer",
        "tone": "warn",
        "since": (computers.get(name) or {}).get("down_since") or alert.get("since") or api.iso(time.time()),
        "own_line": True,
        "cli": "orch monitor computers",
    }


HEALTH_AFTER_S = 180  # as the built-in rule "A computer does not answer": one missed look is no news


def health_doc(root: Path, now: float | None = None) -> dict:
    """Monitor's part of the Health card on Home (ORCH-4922): one chip for the other computers, nothing without any."""
    from . import remote

    now = time.time() if now is None else now
    out = {"schema": "orch.addon-view/1", "generated_at": api.iso(now), "blocks": []}
    if not remote.load(root)[0]:
        return out
    others = api.status(root)["computers"][1:]
    off = sum(c.get("state") == "stopped" for c in others)
    on = [c for c in others if c.get("state") != "stopped"]
    late = api.iso(now - HEALTH_AFTER_S)
    down = sum(c.get("state") == "down" and bool(c.get("down_since")) and c["down_since"] <= late for c in on)
    if not on:
        label, tone = "off", "neutral"
    elif not down and any(c.get("state") == "unknown" for c in on):
        label, tone = "not known", "neutral"
    else:
        up = sum(c.get("state") != "unknown" for c in on) - down
        verb = "answers" if up == 1 else "answer"
        label, tone = f"{up} of {len(on)} {verb}" + (f", {off} off" if off else ""), "warn" if down else "good"
    out["blocks"] = [{"type": "chips", "items": [{"label": f"Computers: {label}", "tone": tone}]}]
    return out


def _hold_words(why: str) -> tuple[str, str]:
    """A hold's row in plain words (Home and `orch needs`): no rule name and no measure name (ORCH-4802)."""
    cause = words.hold_cause(why)
    if cause == "disk":
        return "the disk is nearly full", "They start by themselves once there is room again: free some space."
    reason = "memory is nearly full" if cause == "memory" else "this computer is busy"
    return reason, "They start by themselves when it calms down."


def needs_rows(root: Path) -> list[dict]:
    doc = api.status(root)
    computers = {c.get("id"): c for c in doc.get("computers", [])[1:]}
    rows, down = [], set()
    for h in doc.get("holding", []):
        rows.append(
            {
                "id": f"monitor:hold-{_hash(h['rule'])}",
                "source": "monitor",
                "kind": "monitor:hold",
                "ticket": None,
                "title": f"New helpers wait: {_hold_words(h['why'])[0]}",
                "text": _hold_words(h["why"])[1],
                "tone": "bad",
                "since": h.get("since") or api.iso(time.time()),
                "cli": "orch monitor",
                # ORCH-4565 (owner): "new helpers wait" shows on this workspace's Home only, never on the phone
            }
        )
    for a in doc.get("alerts", []):
        if a.get("do") == "hold_starts":
            continue
        if _is_down(a):
            if a["target"] not in down:  # two rules on one computer say it once
                rows.append(_down_row(a, computers))
            down.add(a["target"])
            continue
        row = {
            "id": f"monitor:{_hash(a['id'])}",
            "source": "monitor",
            "kind": "monitor:suggest" if a.get("proposal") else "monitor:alert",
            "ticket": a.get("ticket") if a.get("ticket") and rules.TID_RE.match(a["ticket"]) else None,
            "title": a["title"][:200],
            "text": (a.get("text") or f"{a['label']}: {a['value']}")[:500],
            "tone": "warn",
            "since": a.get("since") or api.iso(time.time()),
            "cli": "orch monitor",
        }
        if a.get("proposal"):
            label = VERB_WORDS.get(a["verb"], "Clean up")
            row["actions"] = [{"label": label, "verb": a["verb"], "target": a["proposal"]}]
            row["cli"] = f"orch monitor {a['verb']} {a['proposal']}"
        if a.get("metric") == "file_events_gb":  # only a person ends it: never folded into "nothing to do" (ORCH-6815)
            row["title"] = (
                f"A macOS service uses {words.gb(a['value'])} of memory. Restart this computer when it suits you"
            )
            row["own_line"] = True
        if "disk" in a.get("target", "") and not row["ticket"]:
            row["phone"] = True
        rows.append(row)
    return rows


def view_doc(root: Path) -> dict:
    doc = api.status(root)
    f = doc["computers"][0]["four"]
    full = f"{f['days_to_full']:.0f} days to full" if f.get("days_to_full") is not None else None
    blocks: list[dict] = [
        {"type": "stat", "label": "Processor busy", "value": _n(f["cpu_pct"], "%")},
        {
            "type": "stat",
            "label": "Memory used",
            "value": _n(f["memory_pct"], "%"),
            **({"tone": "bad"} if (f["memory_pct"] or 0) > 90 else {}),
        },
        {
            "type": "stat",
            "label": "Disk free" + (f" ({full})" if full else ""),
            "value": _n(f["disk_free_gb"], " GB"),
            **({"tone": "warn"} if f["disk_free_gb"] is not None and f["disk_free_gb"] < 20 else {}),
        },
        {"type": "stat", "label": "Helpers running", "value": f["helpers"]},
    ]
    items = []
    for a in doc.get("alerts", [])[:20]:
        it = {
            "title": a["title"][:120],
            "subtitle": (a.get("text") or f"{a['label']}: {a['value']}")[:200],
            "tone": "warn",
        }
        if a.get("proposal"):
            it["actions"] = [
                {
                    "label": VERB_WORDS.get(a["verb"], "Clean up"),
                    "op": "addon.act",
                    "args": {"verb": a["verb"], "target": a["proposal"]},
                }
            ]
        if a.get("ticket"):
            it["link"] = a["ticket"]
        items.append(it)
    blocks.append(
        {
            "type": "list",
            "title": "Needs a look",
            "items": items,
            "empty": {"title": "Nothing needs a look", "text": "Monitor tells you here when it does."},
        }
    )
    rd = api.rules_doc(root)
    blocks.extend(charts.blocks(root, rd["rules"]))
    blocks.append(
        {
            "type": "table",
            "title": "Rules",
            "compact": True,
            "show": 8,
            "columns": [
                {"key": "title", "label": "Rule", "type": "text"},
                {"key": "state", "label": "State", "type": "text"},
            ],
            "rows": [
                {
                    "cells": {
                        "title": r["title"][:200],
                        "state": {"on": "On", "trying": "Trying", "off": "Off"}.get(r["state"], "Off"),
                    }
                }
                for r in rd["rules"]
            ][:100],
        }
    )
    return {
        "schema": "orch.addon-view/1",
        "generated_at": doc["generated_at"],
        "notice": doc["sentence"][:200],
        "notice_tone": doc["tone"],
        "blocks": blocks,
    }


RESTART_EVERY_S = 600  # before-start starts a dead loop again at most this often (ORCH-3888)


def before_start(root: Path, now: float | None = None, load_now=None, restart=None) -> dict:
    """{"go": false, "why"} while a hold rule fires, its loop is alive and its reason is still true; else go.

    A hold never outlives its cause (ORCH-3888, 10 Dec: the loop died, its hold kept helpers waiting 1.5 h):
    - the loop has not looked in 3 rounds: nothing holds (a missing Monitor never blocks work, R1.1), and the
      start check starts the loop again (at most once in RESTART_EVERY_S);
    - a hold the loop did not confirm in 3 rounds does not hold;
    - a load hold whose load is now under the rule's clear value does not hold (read here, now).
    """
    now = time.time() if now is None else now
    st = store.state(root)
    stale = api.stale_after(root)
    busy = store.busy_at(root)  # a long clean keeps the holds on
    if api.silent(root, st, now):
        (restart or _restart_loop)(root, now)
        return {"go": True}
    holds = [
        h
        for h in (st.get("holds") or {}).values()
        if now - busy <= stale or now - (h.get("seen") or h.get("since") or 0) <= stale
    ]
    holds = [h for h in holds if not _load_cleared(root, h, load_now)]
    if not holds:
        return {"go": True}
    return {"go": False, "why": f"Monitor: {holds[0]['why'][:180]}"}


def _load_cleared(root: Path, hold: dict, load_now=None) -> bool:
    """True when the hold is about the load per core and the load is now under the rule's clear value."""
    rule = store.find_rule(root, hold.get("rule") or "")
    when = (rule or {}).get("when") or {}
    if when.get("metric") != "load_per_core":
        return False
    from . import sample

    if load_now is None:
        ld = sample.load()
        load_now = round(ld[0] / max(1, sample.cores()), 2) if ld else None
    if load_now is None:
        return False
    line = when.get("clear", when.get("over"))
    return isinstance(line, (int, float)) and load_now < line


def _restart_loop(root: Path, now: float) -> None:
    """Start a loop that died (once in RESTART_EVERY_S, a marker in Monitor's run folder); never fails the start."""
    with contextlib.suppress(Exception):  # the start goes on either way
        from orch import runfiles

        from . import service

        if service.stopped_on_purpose(root):  # a person (or orch stop) stopped it: it stays stopped
            return
        from orch.procs import file_lock  # the core's lock: Windows too (fcntl is POSIX only)

        d = runfiles.run_dir(root, "monitor")
        with file_lock(d / "restart.lock", 0) as got:
            if not got:  # two starts at once: only one tries
                return
            mark = d / "restart-tried"
            with contextlib.suppress(OSError, ValueError):
                if 0 <= now - float(mark.read_text(encoding="utf-8").strip()) < RESTART_EVERY_S:
                    return
            mark.write_text(str(now), encoding="utf-8")
            service.start(root)


def cmd_act(args, root: Path) -> int:
    who = actor(args.by)
    verb, target = args.verb, (args.target or [""])[0]
    if verb == "raise":
        return cmd_raise(args, root, target, who)
    if verb in rules.ACTS:
        return cmd_stop_or_clean(args, root, verb, target, who)
    if verb in ("on", "off"):
        ns = argparse.Namespace(**{**vars(args), "sub": verb, "id": target})
        return cmd_rule(ns, root)
    if verb == "seen":
        with _state_locked(root):
            st = store.state(root)
            st.get("alerts", {}).pop(target, None)
            store.save_state(root, st)
        return emit(args, {"seen": target}, "Hidden until it comes back.")
    raise Refused("Monitor knows these clicks: on, off, stop, lower, raise, clean, seen.")


# ---------------------------------------------------------------- loop


def cmd_loop(args, root: Path) -> int:
    from . import service

    if args.cmd == "run":
        import signal

        from . import loop, server

        if loop.test_folder(root) and os.environ.get(loop.TEST_LOOP_ENV) != "1":
            # ORCH-4072: a loop for a test's temp workspace only when the test asked for one (and then it ends
            # with its test, loop.leash)
            print("Monitor runs no loop for a test folder (ORCH_MONITOR_TEST_LOOP=1 allows it).", file=sys.stderr)
            return 2
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        print(f"orch monitor for {root.name} started {api.iso(time.time())}", flush=True)
        srv = server.serve_in_background(root, args.port or service.preferred_port())
        nonce = service.announce(root, srv.server_address[1] if srv else None)
        updated = False
        try:
            loop.run_forever(root)
        except KeyboardInterrupt:
            pass
        except loop.Updated:
            updated = True
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            if not updated:
                service.forget(root, nonce)
        if updated:  # new code installed: the same process (pid, start time, record) runs it from the start
            print(f"orch monitor: new code installed, starting again {api.iso(time.time())}", flush=True)
            sys.stdout.flush()
            if srv:  # on the same port: orch and the dashboard keep the page's address from the start (ORCH-6527)
                os.environ["ORCH_PREFERRED_PORT"] = str(srv.server_address[1])
            try:
                os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])
            except OSError as e:
                print(f"orch monitor: could not start the new code ({e}); start it again: orch monitor start")
                service.forget(root, nonce)
                return 1
        return 0
    if args.cmd == "start":
        try:
            pid = service.start(root)
        except RuntimeError as e:
            raise Refused(str(e)) from None
        url = service.page_url(root)
        return emit(
            args,
            {"running": True, "pid": pid, **({"url": url} if url else {})},
            f"Monitor is running (pid {pid}). Next: orch monitor",
        )
    if args.cmd == "stop":
        if args.target:
            return cmd_stop_or_clean(args, root, "stop", args.target, actor(args.by))
        try:
            res = service.stop(root)
        except RuntimeError as e:
            emit(args, {"stopped": False, "error": str(e)}, str(e))
            return 1
        if (
            store.state(root)["lowered"] and service.running_pid(root) is None
        ):  # a loop that was killed could not do it itself
            from . import lower, sample

            with _state_locked(root):
                lower.lift_all(root, sample.take(), "Monitor stopped")
        if res == "not verified":
            return emit(
                args,
                {"stopped": False, "note": "The recorded process is not Monitor's; nothing was stopped."},
                "The recorded process is not Monitor's; nothing was stopped.",
            )
        return emit(
            args, {"stopped": res == "stopped"}, "Monitor stopped." if res == "stopped" else "Monitor was not running."
        )
    # status: the background contract, plus the numbers
    pid = service.running_pid(root)
    url = service.page_url(root) if pid else None
    data = {"running": bool(pid), **({"pid": pid} if pid else {}), **({"url": url} if url else {})}
    if not args.json:
        print("Monitor's loop is running." if pid else "Monitor's loop is not running. Start it: orch monitor start")
        print(now_text(api.status(root)))
    else:
        print(json.dumps({**data, "monitor": api.status(root)}, ensure_ascii=False, indent=1))
    return 0 if pid else 1


# ---------------------------------------------------------------- parser


def parser() -> argparse.ArgumentParser:
    from orch.plainargs import PlainParser  # here: loop.code_imports imports this module in a bare Python

    p = PlainParser(prog="orch monitor", description="This computer's numbers, rules and what they did.")
    p.add_argument("--dir", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd")

    def s(name, help_):
        x = sub.add_parser(name, help=help_)
        x.add_argument("--json", action="store_true")
        x.add_argument("--by", help=argparse.SUPPRESS)
        return x

    s("now", "one screen: the sentence, the four numbers, disks, helpers, what needs a look")
    ru = s("rules", "every rule, its state and what it does")
    ru.add_argument("view", nargs="?", choices=["now", "past"], help=argparse.SUPPRESS)  # ORCH-4334
    r = s("rule", "show, add, switch on/off, allow wider or remove a rule")
    r.add_argument("sub", choices=["list", "show", "add", "on", "off", "wide", "remove"])
    r.add_argument("id", nargs="?")
    r.add_argument("--watch", help="programs:<pattern> | disk:orch | folders:<entry> | service:<name> | computer")
    r.add_argument("--when", help='"count>2 for 10m", "free_gb<20 for 5m clear 25", "memory_pct>90 for 5m"')
    r.add_argument("--then", choices=list(rules.DOS), default="tell")
    r.add_argument("--offer", choices=list(rules.OFFERS), help="with --then suggest: what its button does")
    r.add_argument("--pick", choices=list(rules.PICKS))
    r.add_argument("--keep", type=int)
    r.add_argument("--entry", help="with --then clean: a catalogue entry (orch monitor clean --list)")
    r.add_argument("--tell", help="starter | home | <ticket id>")
    r.add_argument("--title")
    r.add_argument("--ticket", help="the ticket the rule belongs to (a helper's own ticket by default)")
    r.add_argument("--only-ticket", action="store_true", help="watch only programs this ticket's helper started")
    r.add_argument(
        "--any-ticket",
        action="store_true",
        help="a helper's stop rule for every helper's programs, not only its own run's (a try run, then the person's yes)",
    )
    r.add_argument("--started-by", choices=["orch", "anyone"])
    r.add_argument("--ends", help="ticket_done | never | YYYY-MM-DD")
    r.add_argument("--per-hour", type=int)
    r.add_argument("--computer", help="this | others | <name> (orch monitor computers); others warn and suggest only")
    d = s("dry-run", "what every rule (or one) would do right now; changes nothing")
    d.add_argument("id", nargs="?")
    s("tick", "one look now, with the actions the rules allow")
    lg = s("log", "what the rules did")
    lg.add_argument("--rule")
    lg.add_argument("--ticket")
    lg.add_argument("--limit", type=int, default=50)
    h = s("history", "sample rows")
    h.add_argument("--span", choices=list(api.SPANS), default="1h")
    c = s("clean", "what can be cleaned, or clean one entry or suggestion")
    c.add_argument("target", nargs="?")
    c.add_argument("--list", action="store_true")
    st = s("stop", "stop the loop, or the programs of one suggestion")
    st.add_argument("target", nargs="?")
    lo = s("lower", "slow down the programs of one suggestion (they go on running)")
    lo.add_argument("target")
    ra = s("raise", "full speed again for a ticket's programs, or for all")
    ra.add_argument("target", help="a ticket, other (programs without a ticket) or all")
    s("start", "start the background loop")
    s("status", "is the loop running, and the numbers")
    rn = s("run", "run the loop in this window")
    rn.add_argument("--port", type=int)
    s("computers", "other computers Monitor reads, with their numbers")
    cp = s("computer", "add, check or remove another computer (SSH or winvm, read only)")
    cp.add_argument("sub", choices=["add", "check", "remove"])
    cp.add_argument("name", nargs="?")
    cp.add_argument("--ssh", help="a host from your ssh config (key in your ssh-agent)")
    cp.add_argument("--winvm", help="a winvm clone (read only while it runs; never started)")
    cp.add_argument("--vm", action="store_true", help="it is a virtual computer, not a server")
    cp.add_argument("--production", action="store_true", help="a production server: rules only warn there")
    s("doctor", "why Monitor looks wrong: the last failed look and how big its files are")
    sp = s("spikes", "the last load spikes and what ran then")
    sp.add_argument("-n", type=int, default=10, help="how many (newest last)")
    s("view", "the dashboard tab (orch)")
    s("needs", "rows for orch needs (orch)")
    s("health", "do the other computers answer: the Health card on Home (orch)")
    s("before-start", "may a new helper start now (orch)")
    a = s("act", "a click on the dashboard (orch)")
    a.add_argument("verb")
    a.add_argument("target", nargs="*")
    return p


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv:  # act <verb> --by X --json -- <target>
        i = argv.index("--")
        if any(x.startswith("-") for x in argv[i + 1 :]):  # ORCH-3995: argparse would read it as an option
            print("Refused: a target never starts with -.", file=sys.stderr)
            return 2
        argv = argv[:i] + argv[i + 1 :]
    ap = parser()
    args = ap.parse_args(argv)
    try:
        root = Path(args.dir) if args.dir else find_workspace(Path.cwd())
        if args.cmd in (None, "now"):
            if args.cmd is None:
                args.json = False
            doc = api.status(root)
            return emit(args, doc, now_text(doc))
        if args.cmd == "rules":
            if args.view:  # the rules page's two reads (hidden)
                from . import rulelines

                print(
                    json.dumps(
                        {"line": rulelines.now_line(root)} if args.view == "now" else rulelines.past(root),
                        ensure_ascii=False,
                    )
                )
                return 0
            return cmd_rules(args, root)
        if args.cmd == "rule":
            if args.sub not in ("list", "add") and not args.id:
                raise Refused("Name the rule: orch monitor rule <show|on|off|wide|remove> <id>")
            return cmd_rule(args, root)
        if args.cmd == "dry-run":
            return cmd_dry_run(args, root)
        if args.cmd == "tick":
            from . import loop

            doc = loop.tick(root, wait_remote=True)
            return emit(args, doc, now_text(doc))
        if args.cmd == "doctor":
            return cmd_doctor(args, root)
        if args.cmd == "computers":
            return cmd_computers(args, root)
        if args.cmd == "computer":
            return cmd_computer(args, root)
        if args.cmd == "log":
            return cmd_log(args, root)
        if args.cmd == "history":
            return cmd_history(args, root)
        if args.cmd == "lower":
            return cmd_stop_or_clean(args, root, "lower", args.target, actor(args.by))
        if args.cmd == "raise":
            return cmd_raise(args, root, args.target, actor(args.by))
        if args.cmd == "clean":
            if args.list or not args.target:
                return cmd_clean_list(args, root)
            return cmd_stop_or_clean(args, root, "clean", args.target, actor(args.by))
        if args.cmd in ("start", "stop", "status", "run"):
            return cmd_loop(args, root)
        if args.cmd == "spikes":
            from . import spikes

            rows = spikes.read(root, max(1, min(args.n, spikes.KEEP)))
            text = "\n".join(spikes.words(r) for r in rows) or (
                f"No load spike yet (a spike: more than {spikes.SPIKE_PER_CORE:g} a core)."
            )
            text += "\nNext: orch monitor log  (what the rules did)"
            return emit(args, {"spikes": rows}, text)
        if args.cmd == "view":
            print(json.dumps(view_doc(root), ensure_ascii=False))
            return 0
        if args.cmd == "health":
            print(json.dumps(health_doc(root), ensure_ascii=False))
            return 0
        if args.cmd == "needs":
            print(json.dumps(needs_rows(root), ensure_ascii=False))
            return 0
        if args.cmd == "before-start":
            with contextlib.suppress(OSError, ValueError):
                sys.stdin.read(256_000)  # the request: Monitor answers from its own state
            print(json.dumps(before_start(root)))
            return 0
        if args.cmd == "act":
            return cmd_act(args, root)
        raise Refused("Unknown command. See: orch monitor --help")
    except Refused as e:
        _hand(e, ap, argv)
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}))
        print(f"Refused: {e}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        _hand(e, ap, argv)
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}))
        print(f"Refused: {e}", file=sys.stderr)
        return 2
