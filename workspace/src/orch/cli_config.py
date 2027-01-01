"""`orch config` (agent settings) and `orch agents`."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from orch import (
    adapters,
    addons,
    autoupdate,
    challenger,
    config,
    devexpert,
    diag,
    ghlimit,
    ghmerge,
    history,
    mcplist,
    nextstep,
    ownerpick,
    ownpasses,
    ownskills,
    procs,
    releasekeeper,
    report_tickets,
    sandbox,
    settingrules,
    tickets,
    unblock,
)
from orch.errors import Refused

KEYS = (
    "workspace.agent",
    "workspace.code",
    "workspace.name",
    "workspace.description",
    "workspace.tags",
    "workspace.protected_machines",
    "workspace.ios_builds",
    "workspace.helpers_priority",
    "workspace.tool_mcp",
    "workspace.account_connectors",
    "workspace.personal_skills",
    "workspace.permissions",
    "workspace.live_idle_minutes",
    "workspace.live_max",
    "workspace.auto_max",
    "workspace.background_max",
    "workspace.background_load",
    "workflow.agents_may_finish",
    "workflow.reviewer",
    "workflow.auto_reviewer",
    "workflow.away",
    "workflow.reviewer_answers",
    "workflow.reviewer_kinds",
    "workflow.reviewer_mode",
    "workflow.reviewer_look",
    "workflow.sort",
    "workflow.evidence_challenger",
    "workflow.evidence_challenger_call",
    "workflow.sort_on",
    "workflow.sort_sure",
    "workflow.release_merge",
    "workflow.decision_first",
    "workflow.prepare_on_save",
    "workflow.prepare_daily_limit",
    "workflow.dispatcher",
    "workflow.watchdog",
    "workflow.dispatcher_helpers",
    "workflow.budget_cap_percent",
    "workflow.ready_low",
    "workflow.ready_fill",
    *(f"workflow.{k}" for k in config.WORK_LIMITS),
    "spaces.max_helpers",
    "workflow.copies",
    "workflow.copies_max",
    "workflow.copy_setup",
    "diag.enabled",
    "diag.report_tickets",
    "focus.session_typing",
    "focus.terminal_typing",
    "update.auto",
    *config.INSIGHTS_KEYS,
    *config.DATA_KEYS,
    *ghlimit.SETTING_KEYS,
    "github.accounts",
    "github.dev_expert",
    "github.dev_expert_repo",
    "github.unblock",
    "github.unblock_merge",
    "github.unblock_bases",
    *sandbox.KEYS,
    *releasekeeper.SETTING_KEYS,
    *config.MODEL_KEYS,
    *config.NOTIFY_KEYS,
)
GET_ALIASES = {"record.keep_days": "insights.keep_days", "record.max_mb": "insights.max_mb"}
TEST_PROMPT = "Reply with the word ok"
TEST_TIMEOUT = 60  # seconds


def add_parsers(sub, common) -> None:
    shown = "the helpers found here and the one this folder uses"
    ag = sub.add_parser("agents", parents=[common], help=shown)
    ag = ag.add_subparsers(dest="sub", metavar="<command>")
    t = ag.add_parser("test", parents=[common], help="run an AI tool once with a trivial prompt")
    t.add_argument("name")
    sh = sub.add_parser("share", parents=[common], help=argparse.SUPPRESS)
    sh.add_argument("state", nargs="?", choices=("on", "off", "status"), default="status")
    pv = sub.add_parser("private", parents=[common], help=argparse.SUPPRESS)
    pv.add_argument("state", nargs="?", choices=("status", "move", "allow"), default="status")
    pv.add_argument("name", nargs="?", help="allow: the AI tool name shown by orch private")
    pv.add_argument("--key", help="allow: the key shown by orch private (binds the yes to what you saw)")
    c = sub.add_parser("config", help="settings of this workspace and its helpers").add_subparsers(
        dest="sub", required=True, metavar="<command>"
    )
    g = c.add_parser("get", parents=[common], help="show a setting, or all of them")
    g.add_argument("key", nargs="?", choices=(*KEYS, *GET_ALIASES))
    g.add_argument("--ticket", help="sandbox.*: what is in force for this ticket")
    s = c.add_parser("set", parents=[common], help="change a setting")
    s.add_argument("key", choices=KEYS)
    s.add_argument("value")
    s.add_argument(
        "--if-current", dest="if_current", metavar="OLD", help="insights.*: refuse unless it is OLD"
    )
    s.add_argument("--ticket", help="sandbox.mode, sandbox.network: narrow it for this ticket only")
    ch = c.add_parser("changes", parents=[common], help="who changed what helpers may do, newest first")
    ch.add_argument("--area", help="only this area (its id, as --json lists them)")
    ch.add_argument("--who", choices=("people", "helpers"), help="only changes by people, or by helpers")
    ch.add_argument("--did", action="store_true", help="also what the rules did by themselves")
    ch.add_argument("--before", metavar="TIME", help="only changes older than this time (the next page)")
    ch.add_argument(
        "--limit", type=int, default=200, help="how many changes, and with --did as many rows of those"
    )
    c.add_parser("propose", parents=[common], help="a proposal for the workspace name, description and tags")
    aw = c.add_parser("ask-when", parents=[common], help="the list helpers read before they ask you")
    aw.add_argument("action", nargs="?", choices=("show", "set", "reset"), default="show")
    aw.add_argument("lines", nargs="*", help="set: one rule per argument (after --)")
    pl = c.add_parser("proof-list", parents=[common], help="what finished work must show, by kind of work")
    pl.add_argument("action", nargs="?", choices=("show", "set", "reset"), default="show")
    pl.add_argument("lines", nargs="*", help='set: one line per kind (after --): "code: pull request, tests"')
    a = c.add_parser("agent", parents=[common], help="choose the helper, or add your own command")
    a.add_argument("name_or_add", metavar="add|NAME")
    a.add_argument("name", nargs="?")
    a.add_argument("--command", help="the command that does the work; {prompt} is where the task goes")
    a.add_argument("--prompt-via", choices=("arg", "stdin"), help="how the task reaches the command")
    a.add_argument("--interactive", help="optional: the command that starts it for a live session")


def _actor(args) -> str:
    """Who runs this: --by, else the agent tool seen in the environment, else the person. An agent in the
    environment, or anything inside an orch run (its tool may be one orch does not know), counts as an agent
    whatever --by says."""
    return tickets.acting_by(args)


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def _choose(root: Path, name: str, args) -> str:
    """workspace.agent: the agent this workspace starts."""
    by = _actor(args)
    adapters.load(name, root)  # refuses a name nobody knows
    config.select_agent(root, name, by)
    # ORCH-4156: the saved login rows follow the pick at once, not after the next check (up to 15 minutes)
    try:
        from orch import health

        health.rechoose(root)
    except Exception:  # noqa: BLE001  the pick is saved; the next background check marks the rows
        pass
    return name


def agents_rows(root: Path) -> list[dict]:
    found = {r["name"]: r for r in adapters.detect()}
    entries = config.agent_entries(root)
    chosen = config.agent_name(root)
    rows = []
    for name in list(found) + [n for n in entries if n not in found]:
        a = adapters.load(name, root)
        f = found.get(name)
        if name in entries:
            status = (
                "your command"
                if entries[name].get("command")
                else (
                    f"found {f['version']}"
                    if f and f["found"] and f["version"]
                    else "found"
                    if f and f["found"]
                    else "not found"
                )
            )
        else:
            status = (
                (f"found {f['version']}" if f["version"] else "found") if f and f["found"] else "not found"
            )
        rows.append(
            {
                "name": name,
                "label": a["label"],
                "adapter": a["adapter"],
                "found": bool(f and f["found"]) or bool(entries.get(name, {}).get("command")),
                "version": f["version"] if f else None,
                "can": adapters.describe(name, root) if status != "not found" else "",
                "status": status,
                "chosen": name == chosen,
                "install_url": a.get("install_url"),  # the tool's own install page, None = not known
                "models": bool(a.get("model_args")),  # orch passes the ticket's model to this tool
            }
        )
    return rows


def _agents(args, root: Path) -> None:
    rows = agents_rows(root)
    width = max(len(r["name"]) for r in rows) + 2
    sw = max(len(r["status"]) for r in rows) + 3
    lines = [f"{r['name']:<{width}}{r['status']:<{sw}}{r['can']}".rstrip() for r in rows]
    chosen = next((r for r in rows if r["chosen"]), None)
    if chosen:
        lines.append(f"* {chosen['name']} does the work here")
    else:
        lines.append("No agent chosen here. Pick one: orch config set workspace.agent <name>")
    _out(args, rows, "\n".join(lines))


def test_agent(root: Path, name: str) -> dict:
    """Run the agent once with a trivial prompt: {ok, name, reason}. Writes no ticket or run state."""
    a = adapters.load(name, root)
    label = a["label"]

    def result(ok: bool, reason: str) -> dict:
        return {"name": name, "ok": ok, "reason": reason}

    argv = adapters.render(
        name, "fresh", "oneshot", {"prompt": TEST_PROMPT, "new_session": str(uuid.uuid4())}, root
    )
    if argv is None:
        return result(False, f"{label} cannot be started this way.")
    if not shutil.which(argv[0]):
        return result(False, f"{label} is not installed.")
    stdin = TEST_PROMPT if adapters.prompt_via_stdin(name, root) else None
    t0 = time.monotonic()
    scratch = tempfile.mkdtemp(prefix="orch-agent-test-")  # empty: agent can't touch the workspace
    try:
        return _run_test(argv, stdin, scratch, label, t0, result)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _run_test(argv, stdin, scratch, label, t0, result) -> dict:
    try:
        proc = subprocess.Popen(
            argv,
            cwd=scratch,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=os.name != "nt",
        )
    except OSError as e:
        return result(False, f"The command failed: {str(e).splitlines()[0] if str(e) else 'could not start'}")
    try:
        out, err = proc.communicate(stdin, timeout=TEST_TIMEOUT)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(Exception):
            from orch import runs

            runs.kill_tree(proc.pid)
        with contextlib.suppress(Exception):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.communicate(timeout=5)
        return result(False, f"No answer within {TEST_TIMEOUT} s.")
    took = max(1, round(time.monotonic() - t0))
    if proc.returncode != 0:
        first = next((ln.strip() for ln in (err or out or "").splitlines() if ln.strip()), "")
        return result(False, f"The command failed: {first or f'it stopped with code {proc.returncode}'}")
    if not (out or "").strip():
        return result(False, f"{label} gave no answer.")
    return result(True, f"{label} answered in {took} s.")


def _test(args, root: Path) -> int:
    r = test_agent(root, args.name)
    _out(args, r, r["reason"])
    return 0 if r["ok"] else 1


_Coded = config.InsightsRefused  # a refusal with a contract error code (`{"error", "code"}`, exit 2)

INSIGHTS_SAVED = {
    "insights.share_counts": "Counts leave this computer only when the hub is connected.",
    "insights.share_names": "Counts leave this computer only when the hub is connected.",
    "insights.keep_days": "It applies at the next pruning; nothing is deleted now.",
    "insights.max_mb": "It applies at the next pruning; nothing is deleted now.",
}


def _insights_set(args, root: Path) -> None:
    """The core decides (config.change_insights, one lock): widening (a share switch on, a larger keep_days /
    max_mb than the CURRENT effective value) is a person's decision: op `insights.settings`, target
    `key=value`, the proof verified and spent in the same critical section as the record write. An agent is
    refused before any proof is read. Narrowing is open to anyone and writes the off / lower record (no person
    named); the same value writes nothing and needs no proof. `--if-current` refuses a stale caller
    (`changed`)."""
    key = args.key
    if key in ("insights.share_counts", "insights.share_names"):
        if args.value not in ("on", "off"):
            raise _Coded("Choose on or off.", "invalid")
        value: bool | int = args.value == "on"
    else:
        allowed = config.RETENTION_ALLOWED[key]
        if not (args.value.isascii() and args.value.isdigit()) or int(args.value) not in allowed:
            raise _Coded("Choose one of: " + ", ".join(str(v) for v in allowed) + ".", "invalid")
        value = int(args.value)
    res = config.change_insights(root, key, value, if_current=args.if_current, by=_actor(args))
    now = config.insights_text(res[key])
    text = f"Saved: {key} = {now}. {INSIGHTS_SAVED[key]}" if res["changed"] else f"Already {key} = {now}."
    _out(args, res, text)


def _ask_when(args, root: Path) -> None:
    """`orch config ask-when [show|set|reset]`: the list helpers read before they ask (ORCH-4150).
    Only a person changes it; a helper proposes a line with a card."""
    from orch import askwhen

    if args.action != "show" and not settingrules.is_person(_actor(args)):
        raise Refused(
            "Only a person changes when helpers ask. Propose a line with a card: orch ask <ticket> "
            '"Add this line to When helpers ask you?" --option yes --option no'
        )
    from orch import rulelog

    before = askwhen.read(root)
    if args.action == "set":
        changed = askwhen.save(root, list(args.lines))
        text = "Saved. Helpers read the new list from their next step." if changed else "No change."
    elif args.action == "reset":
        changed = askwhen.reset(root)
        text = (
            "Back to orch's default list. Your list is kept in .orch/ask-when.md.bak."
            if changed
            else "Already orch's default list."
        )
    else:
        changed = False
        text = ""
    now = askwhen.read(root)
    if changed:
        rulelog.record(
            root,
            "ask",
            "Ask list set back to orch's own list" if args.action == "reset" else _ask_change(before, now),
            _actor(args),
            before=_points(before),
            after=_points(now),
        )
    lines = "\n".join(f"- {ln}" for ln in now["lines"])
    head = "Your list:" if now["own"] else "orch's default list:"
    if now.get("unreadable"):  # ORCH-5451: never shown as the default list, helpers read the file themselves
        head = f"Your own list is there, but orch cannot read .orch/{askwhen.FILE}: {now['unreadable']}."
        lines = "orch's default list does not count while that file is there."
    _out(args, {**now, "changed": changed}, (text + "\n" if text else "") + head + "\n" + lines)


def _proof_list(args, root: Path) -> None:
    """`orch config proof-list [show|set|reset]`: what finished work must show (ORCH-4329). Only a person
    changes it; a helper proposes a line with a card."""
    from orch import prooflist, rulelog

    if args.action != "show" and not settingrules.is_person(_actor(args)):
        raise Refused(
            "Only a person changes what finished work must show. Propose a line with a card: orch ask <ticket> "
            '"Add this to What finished work must show?" --option yes --option no'
        )
    before, changed, text = prooflist.read(root), False, ""
    if args.action == "set":
        changed = prooflist.save(root, list(args.lines))
        text = (
            "Saved. The next ticket that goes to Review is checked by this list." if changed else "No change."
        )
    elif args.action == "reset":
        changed = prooflist.reset(root)
        text = (
            f"Back to orch's default list. Your list is kept in .orch/{prooflist.BACKUP}."
            if changed
            else "Already orch's default list."
        )
    now = prooflist.read(root)
    if changed:
        new = [ln for ln in now["lines"] if ln not in before["lines"]]
        said = f"What finished work must show: {new[0]}" if len(new) == 1 else "What finished work must show"
        said = "What finished work must show set back to orch's own list" if args.action == "reset" else said
        rulelog.record(root, "review", said, _actor(args))
    out = {k: v for k, v in now.items() if k != "kinds"} | {"changed": changed}
    head = "Your list:" if now["own"] else "orch's default list:"
    body = "\n".join(f"- {ln}" for ln in now["lines"])
    _out(args, out, (text + "\n" if text else "") + f"{head}\n{body}\n{now['said']}")


def _points(d: dict) -> str:
    if d.get("unreadable"):
        return "a list orch could not read"
    n = len(d.get("lines") or [])
    return f"{n} point{'' if n == 1 else 's'}" + ("" if d.get("own") else " (orch's own list)")


def _ask_change(before: dict, now: dict) -> str:
    """One line for a changed ask list: the point added or taken out when it is one, else the count."""
    old, new = list(before.get("lines") or []), list(now.get("lines") or [])
    added = [ln for ln in new if ln not in old]
    gone = [ln for ln in old if ln not in new]
    if len(added) == 1 and not gone:
        return f"Ask list: added “{added[0]}”"
    if len(gone) == 1 and not added:
        return f"Ask list: took out “{gone[0]}”"
    return f"Ask list changed ({_points({'lines': new, 'own': True})})"


def _shown(v) -> str:
    return ",".join(v) if isinstance(v, list) else str(v)


def _changes(args, root: Path) -> None:
    """`orch config changes`: every recorded change to what helpers may do, with who made it (ORCH-4334)."""
    from orch import rulelog

    rows = rulelog.read(
        root, area=args.area, who=args.who, did=args.did, before=args.before, limit=args.limit
    )
    areas = rulelog.areas(root, rulelog.read(root, limit=1000), now=bool(args.json))
    data = {
        "started": rulelog.started(root),
        "week_start": rulelog.week_start(),
        "changes": rows,
        "areas": areas,
    }
    if rows:
        lines = [
            f"{r['at'][:16].replace('T', ' ')}  {r['what']}  ({r['who_name']}"
            + (", what a rule did" if r.get("kind") == "did" else "")
            + ")"
            for r in rows
        ]
    else:
        lines = ["No change recorded yet."]
    quiet = [a["label"] for a in areas if not a["last"]]
    if quiet:
        lines.append("No change recorded for: " + ", ".join(quiet) + ".")
    _out(args, data, "\n".join(lines))


def _rule_value(root: Path, key: str):
    """The value of a recorded rule key (rulelog.CONFIG_KEYS) before or after `config set`."""
    try:
        return {
            "workflow.reviewer": config.reviewer_on,
            "workflow.auto_reviewer": config.auto_reviewer_on,
            "workflow.away": config.away_on,
            "workflow.reviewer_answers": config.reviewer_answers_on,
            "workflow.reviewer_kinds": config.reviewer_kinds,
            "workflow.reviewer_mode": config.reviewer_mode,
            "workflow.reviewer_look": config.reviewer_look_on,
            "workflow.evidence_challenger": challenger.mode,
            "workspace.protected_machines": config.protected_machines,
        }[key](root)
    except Exception:  # noqa: BLE001 - an unreadable value is recorded as not set
        return None


def _nobody_runs_it(root: Path, on: bool) -> str:
    """ORCH-5761: a Reviewer switch was turned on, but nothing here runs its pass yet: the next step."""
    why = ownpasses.missing(root) if on else None
    return f" {why}" if why else ""


def _sandbox(args, root: Path) -> None:
    """ORCH-4379: sandbox.* for the workspace, or narrowed for one ticket (--ticket)."""
    tid = tickets.resolve(root, args.ticket) if args.ticket else None
    name = args.key.split(".", 1)[1]
    ref = {"ticket": tid} if tid else {}
    if args.sub == "get":
        v = sandbox.chosen(root) if name == "engine" else sandbox.effective(root, tid)[name]
        _out(args, {args.key: v, **ref}, _shown(v) or "(none)")
        return
    who = _actor(args)
    person = ownerpick.person_here(root, who)
    now = sandbox.set_value(root, args.key, args.value, person, tid)
    v = sandbox.chosen(root) if name == "engine" else now[name]
    line = sandbox.start_line(root, tid)
    where = f"for {args.ticket}" if tid else "for this workspace"
    _out(
        args,
        {args.key: v, **ref, "start_line": line},
        f"Saved {where}: {args.key} = {_shown(v) or 'none'}. It applies to the next helper start.\n{line}",
    )


def _config(args, root: Path) -> None:
    from orch import rulelog

    if args.sub == "changes":
        _changes(args, root)
        return
    if args.sub in ("get", "set") and args.key in sandbox.KEYS:
        _sandbox(args, root)
        return
    if getattr(args, "ticket", None):
        raise Refused("--ticket works only with the sandbox settings.")
    if args.sub == "set" and args.key in rulelog.CONFIG_KEYS:  # ORCH-4334: who changed a rule
        before = _rule_value(root, args.key)
        _config_rest(args, root)
        rulelog.record_config(root, args.key, before, _rule_value(root, args.key), _actor(args))
        return
    _config_rest(args, root)


def _config_rest(args, root: Path) -> None:
    if args.sub == "set" and args.key in settingrules.RULES:  # ORCH-4150: one rule for terminal and page
        settingrules.guard(root, args.key, args.value, _actor(args))
    if args.sub == "ask-when":
        _ask_when(args, root)
        return
    if args.sub == "proof-list":
        _proof_list(args, root)
        return
    if args.sub == "propose":  # read-only: the person accepts or edits it in Settings, then it is saved
        from orch import profile_propose

        p = profile_propose.propose(root)
        lines = [
            f"Name: {p['name']}",
            f"Description: {p['description'] or '(none found)'}",
            f"Tags: {', '.join(p['tags']) or '(none found)'}",
            f"Icon: {p['icon'] or '(none found)'}",
            "Nothing was saved. Save it with orch config set workspace.name|description|tags.",
        ]
        _out(args, p, "\n".join(lines))
        return
    if args.sub == "get":
        getters = {
            "workspace.agent": lambda: config.agent_name(root),
            "workspace.code": lambda: config.workspace_code(root),
            "workspace.name": lambda: config.workspace_name(root),
            "workspace.description": lambda: config.workspace_description(root),
            "workspace.tags": lambda: config.workspace_tags(root),
            "workspace.protected_machines": lambda: config.protected_machines(root),
            "workspace.ios_builds": lambda: config.ios_builds(root),
            "workspace.helpers_priority": lambda: config.helpers_priority(root),
            "workspace.tool_mcp": lambda: mcplist.tool_mcp(root),
            "workspace.account_connectors": lambda: mcplist.account_connectors(root),
            "workspace.personal_skills": lambda: ownskills.value(root),
            "workspace.permissions": lambda: config.permissions(root),
            "workspace.live_idle_minutes": lambda: config.live_idle_minutes(root),
            "workspace.live_max": lambda: config.live_max(root) or "none",
            "workspace.auto_max": lambda: config.auto_max(root),
            "workspace.background_max": lambda: procs.bg_limits(root)[0],
            "workspace.background_load": lambda: procs.bg_limits(root)[1],
            "workflow.agents_may_finish": lambda: config.agents_may_finish(root),
            "workflow.reviewer": lambda: config.reviewer_on(root),
            "workflow.auto_reviewer": lambda: config.auto_reviewer_on(root),
            "workflow.away": lambda: config.away_on(root),
            "workflow.reviewer_answers": lambda: config.reviewer_answers_on(root),
            "workflow.reviewer_kinds": lambda: ",".join(config.reviewer_kinds(root)) or "none",
            "workflow.reviewer_mode": lambda: config.reviewer_mode(root),
            "workflow.reviewer_look": lambda: config.reviewer_look_on(root),
            "workflow.sort": lambda: config.sort_mode(root),
            "workflow.evidence_challenger": lambda: challenger.mode(root),
            "workflow.evidence_challenger_call": lambda: challenger.call_setting(root) or "none",
            "workflow.sort_on": lambda: ",".join(config.sort_on(root)) or "none",
            "workflow.sort_sure": lambda: config.sort_sure_text(config.sort_sure_all(root)),
            "workflow.release_merge": lambda: config.release_merge_on(root),
            "workflow.decision_first": lambda: config.decision_first_on(root),
            "workflow.prepare_on_save": lambda: config.prepare_on_save_on(root),
            "workflow.prepare_daily_limit": lambda: config.prepare_daily_limit(root),
            "workflow.dispatcher": lambda: config.dispatcher_on(root),
            "workflow.watchdog": lambda: config.watchdog_on(root),
            "workflow.dispatcher_helpers": lambda: config.dispatcher_helpers(root),
            "workflow.budget_cap_percent": lambda: config.budget_cap_percent(root),
            "workflow.ready_low": lambda: config.ready_low(root),
            "workflow.ready_fill": lambda: config.ready_fill(root),
            **{
                f"workflow.{k}": lambda k=k: "none" if (v := config.work_limit(root, k)) is None else v
                for k in config.WORK_LIMITS
            },
            "spaces.max_helpers": lambda: config.space_max_helpers(root),
            "workflow.copies": lambda: config.copies_mode(root),
            "workflow.copies_max": lambda: config.copies_max(root),
            "workflow.copy_setup": lambda: config.copy_setup(root),
            "diag.enabled": lambda: config.diag_enabled(root),
            "diag.report_tickets": lambda: report_tickets.enabled(root),
            "focus.session_typing": lambda: config.focus_session_typing(root),
            "focus.terminal_typing": lambda: config.focus_terminal_typing(root),
            "update.auto": lambda: autoupdate.enabled(),
            "insights.share_counts": lambda: config.insights_share_counts(root),
            "insights.share_names": lambda: config.insights_share_names(root),
            "insights.keep_days": lambda: config.record_keep_days(root),
            "insights.max_mb": lambda: config.record_max_mb(root),
            **{key: (lambda k=key: config.data_limit(root, k)) for key in config.DATA_KEYS},
            **{key: (lambda k=k: ghlimit.limits()[k]) for key, k in ghlimit.SETTING_KEYS.items()},
            "github.accounts": lambda: ",".join(f"{o}={x}" for o, x in sorted(ghmerge.accounts().items())),
            "github.dev_expert": lambda: devexpert.role(root),
            "github.dev_expert_repo": lambda: devexpert.repo(root),
            "github.unblock": lambda: unblock.role(root),
            "github.unblock_merge": lambda: "on" if unblock.merge_on(root) else "off",
            "github.unblock_bases": lambda: ",".join(unblock.bases(root)),
            **{key: (lambda k=key: releasekeeper.get(root, k)) for key in releasekeeper.SETTING_KEYS},
            **{key: (lambda k=key: config.model_rule(root, k.split(".", 1)[1])) for key in config.MODEL_KEYS},
            **{
                key: (lambda k=key: "on" if config.notify_on(root, k.split(".", 1)[1]) else "off")
                for key in config.NOTIFY_KEYS
                if key != "notify.quiet"
            },
            "notify.quiet": lambda: settingrules._current(root, "notify.quiet"),
        }
        if not args.key:  # one other setting never depends on the sandbox file
            getters.update({k: (lambda v=v: v) for k, v in sandbox.listed(root).items()})
        if args.key:
            key = args.key
            value = getters[GET_ALIASES.get(key, key)]()
            _out(args, {key: value}, _shown(value) if value not in (None, []) else "(not set)")
        else:
            cur = {k: get() for k, get in getters.items()}
            _out(
                args,
                cur,
                "\n".join(f"{k} = {_shown(v)}" for k, v in cur.items() if v not in (None, []))
                or "Nothing is set.",
            )
    elif args.sub == "set" and args.key in config.INSIGHTS_KEYS:
        _insights_set(args, root)
    elif args.sub == "set" and args.key in ghlimit.SETTING_KEYS:
        kind = ghlimit.SETTING_KEYS[args.key]
        v = ghlimit.set_limit(kind, args.value)
        _out(args, {args.key: v}, f"Saved: at most {v} {ghlimit.WHAT[kind]} per hour on this computer.")
    elif args.sub == "set" and args.key == "github.accounts":  # ORCH-3958: per computer, in the orch home
        if not _actor(args).startswith("human:"):  # which login merges for the person: the person decides
            raise Refused("Only a person sets which GitHub login is used here.")
        owner, eq, login = args.value.partition("=")
        if not eq:
            raise Refused("Give owner=login (e.g. acme=pat-work), or owner= to forget it.")
        doc = ghmerge.set_account(owner, login)
        owner = owner.strip().lower()
        _out(
            args,
            {args.key: doc},
            f"Saved: GitHub pull requests of {owner} are read and merged here as {doc[owner]}."
            if owner in doc
            else f"Saved: {owner} uses the active gh sign-in again.",
        )
    elif args.sub == "set" and args.key == "github.dev_expert":
        v = devexpert.set_role(root, args.value)
        _out(
            args,
            {args.key: v},
            f"The Development expert writes to {v}." if v else "The Development expert is off.",
        )
    elif args.sub == "set" and args.key == "github.dev_expert_repo":
        v = devexpert.set_repo(root, args.value)
        _out(
            args,
            {args.key: v},
            f"The Development expert looks at {v}." if v else "No repository for the Development expert.",
        )
    elif args.sub == "set" and args.key == "github.unblock":
        v = unblock.set_role(root, args.value)
        _out(
            args, {args.key: v}, f"The Merge unblocker writes to {v}." if v else "The Merge unblocker is off."
        )
    elif args.sub == "set" and args.key == "github.unblock_merge":
        on = unblock.set_merge(root, args.value)
        _out(
            args,
            {args.key: "on" if on else "off"},
            "The Merge unblocker merges stuck green pull requests."
            if on
            else "The Merge unblocker only reports.",
        )
    elif args.sub == "set" and args.key == "github.unblock_bases":
        v = unblock.set_bases(root, args.value)
        _out(args, {args.key: ",".join(v)}, "The Merge unblocker merges into: " + ", ".join(v) + ".")
    elif args.sub == "set" and args.key in config.MODEL_KEYS:  # ORCH-4150, Only you (settingrules.guard)
        kind = args.key.split(".", 1)[1]
        v = config.set_model_rule(root, kind, args.value)
        label = tickets.KINDS.get(kind, kind)
        _out(
            args,
            {args.key: v},
            f"Saved: {label} tickets start on {v.capitalize()} unless a person picks another model."
            if v != "auto"
            else f"Saved: orch picks the model of {label} tickets from their text again.",
        )
    elif args.sub == "set" and args.key == "notify.quiet":  # ORCH-4150, Only you (settingrules.guard)
        v = config.set_quiet_hours(root, args.value)
        _out(
            args,
            {args.key: v},
            "Quiet hours are off: your phone is told at once."
            if v == "off"
            else f"Quiet hours {v.replace('-', ' to ')}: only a login that runs out today is sent then; "
            "one summary follows.",
        )
    elif args.sub == "set" and args.key in config.NOTIFY_KEYS:  # ORCH-4150, Only you (settingrules.guard)
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        on = args.value == "on"
        config.set_notify(root, args.key.split(".", 1)[1], on)
        what = {"questions": "questions that wait for you", "budget": "a budget nearly used",
                "logins": "logins that run out"}[args.key.split(".", 1)[1]]  # fmt: skip
        _out(
            args,
            {args.key: "on" if on else "off"},
            f"Your phone is {'' if on else 'no longer '}told about {what}.",
        )
    elif args.sub == "set" and args.key in releasekeeper.SETTING_KEYS:
        # the release keeper pushes, dispatches, sources github.release_env and reads production: only a
        # person points it somewhere (turning a setting off is fine for anyone)
        if args.value.strip().lower() not in ("off", "none", "") and not _actor(args).startswith("human:"):
            raise Refused(
                f"Only a person sets {args.key}. Ask the owner to run: orch config set {args.key} ..."
            )
        v = releasekeeper.set_setting(root, args.key, args.value)
        _out(args, {args.key: v}, f"Saved: {args.key} = {v}." if v else f"Cleared: {args.key}.")
    elif args.sub == "set" and args.if_current is not None:
        raise Refused("--if-current is only for the insights.* settings.")
    elif args.sub == "set" and args.key == "workflow.agents_may_finish":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        value = config.set_agents_may_finish(root, args.value == "on", _actor(args))
        _out(args, {"workflow.agents_may_finish": value}, f"Helpers may mark tickets Done: {args.value}.")
    elif args.sub == "set" and args.key == "workflow.reviewer":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        value = config.set_reviewer(root, args.value == "on", _actor(args))
        _out(
            args,
            {"workflow.reviewer": value},
            f"The Reviewer accepts small finished work for you: {args.value}." + _nobody_runs_it(root, value),
        )
    elif args.sub == "set" and args.key == "workflow.reviewer_answers":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        who = _actor(args)
        if args.value == "on" and not who.startswith("human:"):  # answers in the owner's place
            raise Refused("Only the owner turns this on: in their own terminal with orch config set.")
        value = config.set_reviewer_answers(root, args.value == "on", who)
        _out(
            args,
            {"workflow.reviewer_answers": value},
            "Saved: small routine questions are "
            + ("answered for you by the Reviewer." if value else "left for you."),
        )
    elif args.sub == "set" and args.key == "workflow.reviewer_kinds":
        who = _actor(args)
        if not who.startswith("human:"):  # which work is accepted in the owner's place (ORCH-645)
            raise Refused(
                "Only a person changes which kinds the Reviewer accepts: "
                "orch config set in their own terminal."
            )
        kinds = config.set_reviewer_kinds(root, args.value)
        names = ", ".join(tickets.KINDS[k] for k in kinds)
        _out(
            args,
            {"workflow.reviewer_kinds": kinds},
            f"Saved: the Reviewer accepts by itself: {names}. Drafts and designs stay yours."
            if kinds
            else "Saved: the Reviewer accepts no kind of work by itself.",
        )
    elif args.sub == "set" and args.key == "workflow.reviewer_mode":
        who = _actor(args)
        if args.value == "accept" and not who.startswith("human:"):  # closes work in the owner's place
            raise Refused(
                "Only a person lets the Reviewer accept for them: orch config set in their own terminal."
            )
        mode = config.set_reviewer_mode(root, args.value)
        _out(
            args,
            {"workflow.reviewer_mode": mode},
            "Saved: the Reviewer accepts complete work for you and sends open work back; each has an Undo."
            if mode == "accept"
            else "Saved: nothing closes by itself. The Reviewer only proposes; "
            "you accept or send back on Review.",
        )
    elif args.sub == "set" and args.key == "workflow.reviewer_look":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        who = _actor(args)
        if args.value == "on" and not who.startswith("human:"):  # it accepts bigger work for the owner
            raise Refused("Only the owner turns this on: orch config set in their own terminal.")
        value = config.set_reviewer_look(root, args.value == "on", who)
        _out(
            args,
            {"workflow.reviewer_look": value},
            f"The Reviewer gives bigger finished work a second look: {args.value}."
            + ("" if config.reviewer_on(root) else " It works once workflow.reviewer is on too."),
        )
    elif args.sub == "set" and args.key == "workflow.evidence_challenger":
        from orch import worktrees

        if args.value not in challenger.MODES:
            raise Refused("Choose " + " or ".join(challenger.MODES) + ".")
        who = _actor(args)
        if args.value != "off" and (
            not who.startswith("human:") or worktrees._agent_ticket(root) is not None
        ):
            raise Refused(
                "Only a person turns this on: orch config set in their own terminal."
            )  # it costs money
        config.set_key(root, "workflow", "evidence_challenger", args.value)
        _out(
            args,
            {"workflow.evidence_challenger": args.value},
            "Saved: work moved to Review gets a second check of each part of Done when; its points go on the "
            "ticket and "
            + (
                "nothing is sent back."
                if args.value == "watch"
                else "a part it does not see sends the work back to its helper, twice at most in all."
            )
            + (
                ""
                if challenger.call_setting(root)
                else " Set the call too: workflow.evidence_challenger_call."
            )
            if args.value != "off"
            else "Saved: no second check of finished work.",
        )
    elif args.sub == "set" and args.key == "workflow.evidence_challenger_call":
        from orch import seccall, worktrees

        who = _actor(args)
        if not who.startswith("human:") or worktrees._agent_ticket(root) is not None:  # the person's commands
            raise Refused("Only a person sets this: orch config set in their own terminal.")
        value = "" if args.value in ("", "none") else seccall.check_commands(args.value)
        config.set_key(root, "workflow", "evidence_challenger_call", value or None)
        _out(
            args,
            {"workflow.evidence_challenger_call": value or "none"},
            "Saved: the evidence challenger's call.",
        )
    elif args.sub == "set" and args.key == "workflow.sort":
        who = _actor(args)
        if args.value != "off" and not who.startswith("human:"):  # it calls a model: costs money
            raise Refused("Only a person turns this on: orch config set in their own terminal.")
        value = config.set_sort_mode(root, args.value, who)
        _out(
            args,
            {"workflow.sort": value},
            "Saved: items orch cannot put on a ticket get a guess where they belong; nothing moves. "
            "See the guesses: orch chat sorted"
            if value == "suggest"
            else "Saved: orch guesses no ticket for items; the program rules alone sort them.",
        )
    elif args.sub == "set" and args.key == "workflow.sort_on":
        # ORCH-3063: sure guesses go on the ticket by themselves for these sources. Only a person adds a
        # source (it moves items); anyone may take one away (back to suggest only).
        who = _actor(args)
        from orch import inbox_drop

        want = config._parse_sort_on(args.value)
        if set(want) - set(config.sort_on(root)) and not who.startswith("human:"):
            raise Refused("Only a person turns sorting on: orch config set in their own terminal.")
        value = config.set_sort_on(root, args.value, who)
        if not value:
            text = "Saved: suggest only. orch guesses where items belong and moves nothing."
        else:
            text = (
                f"Saved: sure guesses for items from {' and '.join(value)} go on their ticket by themselves; "
                "nothing starts a helper. Undo: orch config set workflow.sort_on none"
            )
            if config.sort_mode(root) != "suggest":
                text += " It works once guessing is on: orch config set workflow.sort suggest"
            if set(value) & set(inbox_drop.OUTSIDE):  # ORCH-4547: the same note as Settings > Inbox
                text += "\n" + inbox_drop.OUTSIDE_NOTE
        _out(args, {"workflow.sort_on": value}, text)
    elif args.sub == "set" and args.key == "workflow.sort_sure":
        # ORCH-4001: how sure a guess must be to go on its ticket by itself, per source (default 80). Only a
        # person lowers a level (more items move by themselves); anyone may raise one.
        who = _actor(args)
        want, have = config._parse_sort_sure(args.value), config.sort_sure_all(root)
        lower = any(
            want["by_source"].get(s, want["default"]) < have["by_source"].get(s, have["default"])
            for s in config.SORT_ON_SOURCES
        )
        if lower and not who.startswith("human:"):
            raise Refused(
                "Only a person lowers the level: orch config set in their own terminal or Settings."
            )
        d = config.set_sort_sure(root, args.value, who)
        extra = ", ".join(f"{s} {n}%" for s, n in d["by_source"].items())
        _out(
            args,
            {"workflow.sort_sure": d},
            f"Saved: a guess goes on its ticket by itself when it is at least {d['default']}% sure"
            + (f" ({extra})" if extra else "")
            + ", for the sources in workflow.sort_on.",
        )
    elif args.sub == "set" and args.key == "workflow.prepare_on_save":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        who = _actor(args)
        if args.value == "on" and not who.startswith("human:"):  # it starts helpers that cost money
            raise Refused("Only a person turns this on: orch config set in their own terminal or Settings.")
        value = config.set_prepare_on_save(root, args.value == "on", who)
        _out(
            args,
            {"workflow.prepare_on_save": value},
            "Saved: saving a ticket "
            + ("prepares the ticket with a helper." if value else "keeps the ticket as written until Start."),
        )
    elif args.sub == "set" and args.key == "workflow.prepare_daily_limit":
        who = _actor(args)
        old = config.prepare_daily_limit(root)
        try:
            want = int(str(args.value).strip())
        except ValueError:
            want = -1
        if want > old and not who.startswith("human:"):  # a higher limit spends more
            raise Refused(
                "Only a person raises the daily Prepare limit: orch config set in their own terminal."
            )
        value = config.set_prepare_daily_limit(root, args.value)
        _out(
            args,
            {"workflow.prepare_daily_limit": value},
            f"Saved: at most {value} tickets are prepared in 24 hours.",
        )
    elif args.sub == "set" and args.key == "workflow.auto_reviewer":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        who = _actor(args)
        if args.value == "on" and not who.startswith("human:"):  # new tickets then start without human review
            raise Refused("Only the owner turns this on: orch config set in their own terminal.")
        value = config.set_auto_reviewer(root, args.value == "on", who)
        _out(
            args,
            {"workflow.auto_reviewer": value},
            "Saved: new tickets start with “I review the result” "
            + ("off (the Auto Reviewer checks them)." if value else "on.")
            + _nobody_runs_it(root, value),
        )
    elif args.sub == "set" and args.key == "workflow.watchdog":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        if args.value == "on" and not _actor(args).startswith("human:"):  # it starts paid helpers by itself
            raise Refused(
                "Only a person turns this on. Ask them with a card they run in one click: "
                'orch ask <ticket> "Turn on the watchdog?" --run "orch config set workflow.watchdog on"'
            )
        from orch import managerservice

        value = args.value == "on"
        managerservice.set_watchdog(root, value, _actor(args))
        _out(
            args,
            {"workflow.watchdog": value},
            "The watchdog is on: when something orch depends on fails, one ticket opens and a helper "
            "starts on it. It looks every few minutes while automation runs here."
            if value
            else "The watchdog is off: a failure opens no ticket by itself.",
        )
    elif args.sub == "set" and args.key == "workflow.dispatcher":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        who = _actor(args)
        if args.value == "on" and not who.startswith("human:"):  # it starts paid helpers by itself
            # ORCH-2964: a plain question's "Turn it on" cannot be applied by the helper; a run card can
            raise Refused(
                "Only the owner turns this on. Ask them with a card they run in one click: "
                'orch ask <ticket> "Turn on the dispatcher?" --run "orch config set workflow.dispatcher on"'
            )
        value = config.set_dispatcher(root, args.value == "on", who)
        _out(
            args,
            {"workflow.dispatcher": value},
            (
                f"The dispatcher keeps up to {config.auto_max(root)} helpers working (Helpers working at "
                "once), fewer while the weekly budget runs ahead of pace or the computer is busy. "
                + (ownpasses.missing(root) or "It looks for the next ticket every minute.")
            )
            if value
            else "The dispatcher is off: tickets start only when someone starts them.",
        )
    elif args.sub == "set" and args.key == "workflow.dispatcher_helpers":
        v = args.value.strip()
        if not (v.isascii() and v.isdigit()):
            raise Refused(f"Give a number of helpers from 1 to {config.HELPERS_MOST}.")
        # more helpers spend more: raising is the owner's choice
        if int(v) > config.dispatcher_helpers(root) and not _actor(args).startswith("human:"):
            raise Refused(
                "Only the owner raises this: orch config set in their own terminal. Lowering is fine."
            )
        n = config.set_dispatcher_helpers(root, v)
        _out(
            args,
            {"workflow.dispatcher_helpers": n},
            f"Saved: Helpers working at once = {n} (workspace.auto_max); the budget start keeps up to {n}.",
        )
    elif args.sub == "set" and args.key == "spaces.max_helpers":
        v = args.value.strip()
        if not (v.isascii() and v.isdigit()):
            raise Refused("Give a number of helpers from 1 to 10.")
        # more helpers spend more: raising is the owner's choice
        if int(v) > config.space_max_helpers(root) and not _actor(args).startswith("human:"):
            raise Refused(
                "Only the owner raises this: orch config set in their own terminal. Lowering is fine."
            )
        n = config.set_space_max_helpers(root, v)
        _out(
            args,
            {"spaces.max_helpers": n},
            f"Saved: at most {n} helper{'s' if n != 1 else ''} at once in one space, its lead counted once.",
        )
    elif args.sub == "set" and args.key == "workflow.budget_cap_percent":
        v = args.value.strip().rstrip("%").strip()
        if not (v.isascii() and v.isdigit()):
            raise Refused("Give a percent from 50 to 100.")
        # a higher cap spends more: raising is the owner's choice
        if int(v) > config.budget_cap_percent(root) and not _actor(args).startswith("human:"):
            raise Refused(
                "Only the owner raises this: orch config set in their own terminal. Lowering is fine."
            )
        n = config.set_budget_cap_percent(root, v)
        _out(
            args,
            {"workflow.budget_cap_percent": n},
            f"Saved: the dispatcher aims to use {n} % of the weekly budget by each reset.",
        )
    elif args.sub == "set" and args.key in ("workflow.ready_low", "workflow.ready_fill"):
        # who may raise it: settingrules.guard
        if args.key == "workflow.ready_low":
            n = config.set_ready_low(root, args.value)
        else:
            n = config.set_ready_fill(root, args.value)
        low, fill = config.ready_low(root), config.ready_fill(root)
        _out(
            args,
            {args.key: n},
            (
                f"Saved: with fewer than {low} tickets ready to start, the dispatcher moves up to {fill} "
                "from Backlog to To do in each pass."
                + ("" if config.dispatcher_on(root) else " It does nothing while the dispatcher is off.")
            )
            if low
            else "Saved: filling To do from Backlog is off (workflow.ready_low is 0).",
        )
    elif args.sub == "set" and args.key.removeprefix("workflow.") in config.WORK_LIMITS:
        # who may raise it: settingrules.guard
        n = config.set_work_limit(root, args.key.removeprefix("workflow."), args.value)
        _out(
            args,
            {args.key: "none" if n is None else n},
            f"Saved: {settingrules.RULES[args.key][1]}: {'no limit' if n is None else f'at most {n}'}.",
        )
    elif args.sub == "set" and args.key == "workflow.away":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        who = _actor(args)
        if args.value == "on" and not who.startswith("human:"):  # answers and accepts for the owner
            raise Refused("Only the owner turns this on: orch config set in their own terminal.")
        value = config.set_away(root, args.value == "on", who)
        _out(
            args,
            {"workflow.away": value},
            "Saved: Away mode is "
            + (
                "on: the Auto Reviewer accepts finished work and answers cards with the helper's "
                "recommendation at once, on tickets with “I review the result” off."
                if value
                else "off."
            ),
        )
    elif args.sub == "set" and args.key == "workflow.decision_first":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        value = config.set_decision_first(root, args.value == "on")
        _out(
            args,
            {"workflow.decision_first": value},
            "Saved: Review cards show "
            + ("You decide, If you wait and What matters first." if value else "as before."),
        )
    elif args.sub == "set" and args.key == "workflow.release_merge":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        who = _actor(args)
        if args.value == "on" and not who.startswith("human:"):  # merges into main with the owner's login
            raise Refused(
                "Only the owner turns this on: in Settings, or orch config set in their own terminal."
            )
        value = config.set_release_merge(root, args.value == "on", who)
        _out(
            args,
            {"workflow.release_merge": value},
            "Saved: a release merges "
            + ("by itself once every check is green." if value else "only when you click Merge."),
        )
    elif args.sub == "set" and args.key in config.DATA_KEYS:
        v = config.set_data_limit(root, args.key, args.value)
        _out(args, {args.key: v}, f"Saved: {args.key} = {v}. The next daily clean-up uses it.")
    elif args.sub == "set" and args.key in ("workflow.copies", "workflow.copies_max", "workflow.copy_setup"):
        if args.key == "workflow.copies":
            v = config.set_copies_mode(root, args.value)
            text = f"Saved: separate copies = {v}."
        elif args.key == "workflow.copies_max":
            v = config.set_copies_max(root, args.value, _actor(args))
            text = f"Saved: at most {v} separate copies at once."
            if v is None:
                v = "auto"
                now = config.copies_max(root)
                text = f"Saved: the number of separate copies is automatic again ({now} now)."
        else:
            v = config.set_copy_setup(root, args.value)
            text = f"Saved: a new copy is prepared with: {v}." if v else "Saved: nothing runs in a new copy."
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "focus.session_typing":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        value = config.set_focus_session_typing(root, args.value == "on")
        _out(
            args,
            {"focus.session_typing": value},
            "Saved: typing into the helper's screen is " + ("on." if value else "off."),
        )
    elif args.sub == "set" and args.key == "focus.terminal_typing":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        value = config.set_focus_terminal_typing(root, args.value == "on")
        _out(
            args,
            {"focus.terminal_typing": value},
            "Saved: typing into the plain terminal is " + ("on." if value else "off."),
        )
    elif args.sub == "set" and args.key == "update.auto":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        value = autoupdate.set_enabled(args.value == "on", _actor(args))
        _out(
            args,
            {"update.auto": value},
            "Saved: orch updates by itself " + ("at a quiet moment." if value else "no more."),
        )
    elif args.sub == "set" and args.key == "diag.report_tickets":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        got = report_tickets.set_enabled(root, args.value == "on")
        if args.value == "on":
            text = (
                "Saved: new problem reports, made here or shared through the relay, "
                "become tickets with a helper."
                + (
                    f" The {got['marked_seen']} report(s) already here stay as they are."
                    if got["marked_seen"]
                    else ""
                )
                + " It needs the automation add-on turned on."
            )
        else:
            text = "Saved: problem reports no longer become tickets by themselves."
        _out(args, got, text)
    elif args.sub == "set" and args.key == "diag.enabled":
        if args.value not in ("on", "off"):
            raise Refused("Choose on or off.")
        if args.value == "off":
            diag.log("diag.disabled", "warn", root=root, actor=_actor(args))  # written before it stops
        value = config.set_diag_enabled(root, args.value == "on")
        diag.forget_settings()
        _out(
            args,
            {"diag.enabled": value},
            "Saved: the debug log is "
            + ("on." if value else "off. New lines are not written; old files stay."),
        )
    elif args.sub == "set" and args.key in ("workspace.name", "workspace.description", "workspace.tags"):
        what = args.key.split(".")[1]
        v = config.set_profile_field(root, what, args.value, _actor(args))
        if what == "tags":
            text = f"Saved: the workspace tags are {', '.join(v)}." if v else "Saved: no tags."
        else:
            text = f"Saved: the workspace {what} is {v!r}." if v else f"Saved: no {what}."
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "workspace.protected_machines":
        if _actor(args).startswith("agent:"):
            raise Refused("Only a person changes the list of protected machines.")
        v = config.set_protected_machines(root, args.value)
        text = (
            f"Saved: protected machines are {', '.join(v)}. "
            "Outside a release or deploy step a helper is stopped from connecting to them by mistake, when "
            "its tool shows orch each command first; a helper with another tool is not stopped."
            if v
            else "Saved: no protected machines."
        )
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "workspace.ios_builds":
        if _actor(args).startswith("agent:"):
            raise Refused("Only a person changes where iOS builds run.")
        v = config.set_ios_builds(root, args.value)
        text = (
            "Saved: iOS builds and tests run in CI only. Helpers start no iOS Simulator and no Xcode "
            "build on this computer."
            if v == "ci"
            else "Saved: helpers may build and test the iOS app on this computer."
        )
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "workspace.helpers_priority":
        v = config.set_helpers_priority(root, args.value)
        text = (
            "Saved: this workspace's helpers give way to other programs when the computer is full. "
            "It counts for helpers that start from now on."
            if v == "low"
            else "Saved: helpers that start from now on run at normal priority."
        )
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "workspace.tool_mcp":
        if _actor(args).startswith("agent:"):
            raise Refused("Only a person changes which MCP servers helpers get.")
        v = mcplist.set_tool_mcp(root, args.value)
        text = (
            "Saved: helpers get the workspace's MCP servers and the tools' own servers too."
            if v == "on"
            else "Saved: helpers get only the workspace's MCP servers"
            + (" and the ones the relay admin shared." if "relay" in addons.active(root) else ".")
        )
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "workspace.account_connectors":
        if _actor(args).startswith("agent:"):
            raise Refused("Only a person turns the tools' account connectors on or off here.")
        v = mcplist.set_account_connectors(root, args.value)
        text = (
            "Saved: helpers here get the connectors of the tool's account too."
            if v == "on"
            else "Saved: helpers here get no connectors of the tool's account."
        )
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "workspace.personal_skills":
        if _actor(args).startswith("agent:"):
            raise Refused("Only a person turns personal skills on or off here.")
        v = ownskills.set_value(root, args.value)
        text = (
            "Saved: helpers here get your personal skills too."
            if v == "on"
            else "Saved: helpers here get no personal skills, only the ones you turn on."
        )
        _out(args, {args.key: v}, text)
    elif args.sub == "set" and args.key == "workspace.code":
        code = config.set_code(root, args.value)
        _out(
            args,
            {"workspace.code": code},
            f"Saved: workspace.code = {code}. New tickets get {code}-<n>; existing keys stay as they are.",
        )
    elif args.sub == "set" and args.key == "workspace.permissions":
        who = _actor(args)
        mode = config.set_permissions(root, args.value, who)
        from orch import init as init_mod

        reach = init_mod.reach_note(root)  # ORCH-4460: "auto" can mean no network for the helper chosen here
        _out(
            args,
            {"workspace.permissions": mode, **({"note": reach} if reach else {})},
            f"Saved: workspace.permissions = {mode}. It applies to the next agent start."
            + (f"\n{reach}" if reach else ""),
        )
    elif args.sub == "set" and args.key == "workspace.live_max":
        n = config.set_live_max(root, args.value)
        _out(
            args,
            {"workspace.live_max": n or "none"},
            "Saved: workspace.live_max = none. Any number of helpers may work at once."
            if n is None
            else f"Saved: workspace.live_max = {n}. When {n} helpers work at once, the next waits in line.",
        )
    elif args.sub == "set" and args.key == "workspace.auto_max":
        n = config.set_auto_max(root, args.value)
        _out(
            args,
            {"workspace.auto_max": n},
            f"Saved: workspace.auto_max = {n}. While {n} helper{' works' if n == 1 else 's work'} here, "
            "yours "
            "counted too, orch starts no more by itself; the next waits in line. Your own starts never wait "
            "for it.",
        )
    elif args.sub == "set" and args.key == "workspace.background_max":
        n = config.set_background_max(root, args.value)
        _out(
            args,
            {"workspace.background_max": n},
            f"Saved: workspace.background_max = {n}. orch runs at most {n} background tasks at once here.",
        )
    elif args.sub == "set" and args.key == "workspace.background_load":
        x = config.set_background_load(root, args.value)
        _out(
            args,
            {"workspace.background_load": x},
            f"Saved: workspace.background_load = {x:g}. Background work waits while the load per processor "
            f"core is over {x:g}.",
        )
    elif args.sub == "set" and args.key == "workspace.live_idle_minutes":
        mins = config.set_live_idle_minutes(root, args.value)
        _out(
            args,
            {"workspace.live_idle_minutes": mins},
            f"Saved: workspace.live_idle_minutes = {mins}. Live sessions close after that long idle; "
            "Continue picks the conversation up again.",
        )
    elif args.sub == "set":
        name = _choose(root, args.value, args)
        _out(
            args,
            {"workspace.agent": name},
            f"Saved: workspace.agent = {name}. {adapters.describe(name, root)}.",
        )
    else:
        if args.name_or_add == "add":
            if not args.name or not args.command:
                raise Refused(
                    'Say the name and the command: orch config agent add <name> --command "... {prompt}"'
                )
            if args.name in adapters.builtin_names():
                raise Refused(f"'{args.name}' is a built-in agent; pick another name.")
            by = _actor(args)
            if not config.NAME_RE.fullmatch(args.name):
                raise Refused(
                    f"'{args.name}' is not a name orch can use. Use lowercase letters, digits and '-'."
                )
            for what, v in (("command", args.command), ("live command", args.interactive)):
                if v is not None and not (1 <= len(v) <= 500 and "\n" not in v and "\r" not in v):
                    raise Refused(f"The {what} must be one line of at most 500 characters.")
            config.add_agent(  # approve ONLY what was typed (add_agent checks the file)
                root,
                args.name,
                args.command,
                args.interactive,
                prompt=args.prompt_via,
                approve=True,
                by=by,
            )
            tail = (
                "starts fresh each run; no live steps"
                if not args.interactive
                else "starts fresh each run; live session possible"
            )
            _out(args, {"agent": args.name}, f"Added {args.name} ({tail}).")
        else:
            name = _choose(root, args.name_or_add, args)
            _out(args, {"workspace.agent": name}, f"Saved: workspace.agent = {name}.")


def _share(args, root: Path) -> None:
    """Share with team: one stable block in the team's AGENTS.md and merge=union in .gitattributes.
    Off removes both."""
    from orch import harness

    if args.state != "status":
        (harness.share_on if args.state == "on" else harness.share_off)(root)
    on = harness.share_state(root)
    _out(
        args,
        {"shared": on},
        "Shared with your team: AGENTS.md has the orch entry."
        if on
        else "Not shared: the orch files stay on this computer.",
    )


def private_lines(root: Path) -> list[str]:
    """The git notes for `orch status` / `orch private`: what the team repo holds, the next step, a committed
    agent command that is ignored. [] when there is nothing to say."""
    from orch import harness

    s = harness.private_summary(root)
    out = []
    if s["files"]:
        out += [
            harness.private_words(s),
            "Move to private: removes them from the team repo, keeps your files (orch private move).",
        ]
    for p in config.pending_agents(root):
        shown = "; ".join(f"{k}: {p[k]}" for k in ("adapter", "command", "interactive", "prompt") if p[k])
        if p["showable"]:
            out.append(
                f"This workspace asks to run an agent '{p['name']}' ({shown}). "
                f"Allow on this machine: orch private allow {p['name']} --key {p['key']}"
            )
        else:
            out.append(
                "This workspace asks to run a command orch can't show safely. Not allowed; it is not run."
            )
    return out


def _private(args, root: Path) -> None:
    """`orch private [status|move]`: orch files the team repo already tracks that are not shared with the
    team (shared: .orch/.gitignore, workspace.toml). `move` is a person's action (git rm --cached on them;
    nothing is committed, the files stay)."""
    from orch import harness

    if args.state == "allow":
        if not args.name or not args.key:
            raise Refused("Say which one: orch private allow <name> --key <key> (orch private shows both).")
        if not (config.NAME_RE.fullmatch(args.name) and re.fullmatch(r"[0-9a-f]{64}", args.key)):
            raise Refused("Look at orch private again: that name or key is not one it showed.")
        shown = next((p for p in config.pending_agents(root) if p["name"] == args.name), None)
        if shown is None or not shown["showable"] or shown["key"] != args.key:
            raise Refused("That command is not waiting for a yes here (or changed). Look at: orch private")
        done = config.allow_agent(root, args.name, args.key, _actor(args))
        _out(args, {"allowed": [done]}, f"Allowed on this computer: {done}.")
        return
    if args.state == "move":
        who = _actor(args)
        config.person_only(who, "takes files out of the team repo")
        moved = harness.move_to_private(root, who)
        if args.json:
            print(json.dumps({"moved": len(moved)}))
        else:
            print(
                f"Moved {len(moved)} file{'s' if len(moved) != 1 else ''} out of the team repo. "
                "Your files stay here. "
                "Commit the removal when you are ready; older commits keep their copies."
                if moved
                else "Nothing to move."
            )
        return
    s = harness.private_summary(root)
    data = {
        "committed": s["counts"],
        "count": len(s["files"]),
        "config_tracked": s["config_tracked"],
        "pending_agents": config.pending_agents(root),
        "agent_command_ignored": bool(config.pending_agents(root)),
        "lines": private_lines(root),
    }
    _out(args, data, "\n".join(data["lines"]) or "No private orch files are committed in the team repo.")


def dispatch(args, root: Path) -> bool:
    if args.cmd == "private":
        _private(args, root)
        return True
    if args.cmd == "agents":
        if getattr(args, "sub", None) == "test":
            raise SystemExit(_test(args, root))
        _agents(args, root)
    elif args.cmd == "config":
        _config(args, root)
    elif args.cmd == "share":
        _share(args, root)
    else:
        return False
    return True
