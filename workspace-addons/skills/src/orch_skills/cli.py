"""orch skills list|on|off|remove|restore|check|delete|new|bin|history|checkup|propose|needs|seen|act|run|start|stop|status (contract: contracts/addons/skills/README.md)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

from . import bin as skill_bin
from . import changes, checkup, model
from . import checkup_core as cc
from .switches import Refused

VERBS = ("on", "off")
OTHER = ("remove", "restore", "check")  # a shared skill out / back; ask the helper tool about the sign-in state
APP_VERBS = ("apps-on", "apps-off")  # a service's app in a Chat answer: shows without asking, or asks first
APP_TARGET = re.compile(r"apps:([A-Za-z0-9_][A-Za-z0-9_.-]{0,119}):([0-9a-f]{16})")  # the code: what the person saw
BIN_VERBS = ("delete", "new")  # a workspace or computer skill into the bin; a new draft skill (restore: bin ids too)
NEW_TARGET = re.compile(r"skill:workspace:[a-z0-9-]{1,64}")
# The health check's clicks (ORCH-4795): act verb -> the `orch skills checkup` word it runs
HEALTH = {
    "health-start": "start",
    "health-weekly": "weekly",
    "health-test": "test",
    "health-accept": "accept",
    "health-undo": "rollback",
    "health-dismiss": "reject",
}
HISTORY_WORD = {
    "on": "turned on",
    "off": "turned off",
    "remove": "removed",
    "restore": "restored",
    "edited": "edited",
    "delete": "moved to the bin",
    "new": "made as a draft",
    "apps-on": "app shows in Chat without asking",
    "apps-off": "app asks first in Chat",
    "arrived": "arrived from your admin",
    "updated": "updated by your admin",
    "seen": "marked the new and changed shared skills as seen",
}
TARGET = re.compile(r"(skill|instructions|service|login):(orch|workspace|admin|mine|account):[A-Za-z0-9_.@-]{1,120}")
HISTORY = Path(".orch") / "addons" / "skills" / "history.jsonl"
KIND_WORD = {"skills": "Skills", "instructions": "Instructions", "services": "Connected services", "logins": "Logins"}


def _root(start: str) -> Path:
    p = Path(start).absolute()
    for q in (p, *p.parents):
        if (q / ".orch").is_dir():
            return q
    raise Refused("No orch workspace here. Run orch init first, or go to your workspace folder.")


# The one rule for who did something is orch core's (orch.personid, ORCH-3473): agent:<tool> or human:<name or
# sign-in id>, letters of any language. This copy only serves an install without the core next to it; a core test
# keeps it equal to the core's.
_ACTOR_RULE = re.compile(r"(agent|human):(?! )[\w .@'-]{1,64}(?<! )")


def valid_actor(who) -> bool:
    """`who` may be written as who did something (the core's rule)."""
    try:
        from orch import personid
    except ImportError:
        import unicodedata

        return isinstance(who, str) and bool(_ACTOR_RULE.fullmatch(unicodedata.normalize("NFC", who)))
    return personid.valid_actor(who)


def login_actor(user) -> str:
    """`human:<computer login>` cleaned to the core's rule (umlauts kept), never empty."""
    try:
        from orch import personid
    except ImportError:
        name = re.sub(r"[^\w.@'-]", "_", user if isinstance(user, str) else "")[:64]
        return "human:" + (name or "user")
    return personid.login_actor(user)


def _actor(explicit: str | None) -> str:
    if explicit:
        who = " ".join(explicit.split())[:70]
        if not valid_actor(who):
            raise Refused(f"'{explicit}' is not a valid name for the history.")
        return who
    if os.environ.get("ORCH_RUN") or os.environ.get("ORCH_AGENT"):
        return "agent:" + (re.sub(r"[^A-Za-z0-9_.@-]", "_", os.environ.get("ORCH_AGENT") or "helper")[:64] or "helper")
    try:
        import getpass

        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    return login_actor(user)


def _log(root: Path, who: str, what: str, item: dict) -> None:
    from .switches import safe_path

    path = safe_path(root, HISTORY)
    path.parent.mkdir(parents=True, exist_ok=True)
    path = safe_path(root, HISTORY)
    row = {"at": model.now(), "who": who, "what": what, "item": item["id"], "name": item["name"]}
    if "version" in item:
        row["version"] = item["version"]
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    _rule_log(root, who, what, item)


RULE_WORD = {
    "on": "turned on",
    "off": "turned off",
    "remove": "removed",
    "restore": "put back",
    "edited": "edited",
    "delete": "moved to the bin",
    "new": "made as a draft",
    "apps-on": "shows its app in Chat without asking",
    "apps-off": "asks before it shows its app in Chat",
}


def _rule_what(what: str, name, kind) -> str:
    word = {"skill": "Skill", "instructions": "Instructions", "service": "Service", "login": "Login"}.get(
        str(kind), "Item"
    )
    return f"{word} \u201c{name}\u201d {RULE_WORD.get(what, what)}"


def _rule_log(root: Path, who: str, what: str, item: dict) -> None:
    """The one rules log (orch.rulelog, area skills): a short plain line next to the add-on's own history.
    Never raises: the change is already made."""
    try:
        from orch import rulelog

        rulelog.record(root, "skills", _rule_what(what, item.get("name"), item.get("kind")), who)
    except Exception:  # noqa: BLE001, S110 - the change is already made; the log line is extra
        pass


def _arrival_logger(root: Path):
    """A shared skill that arrived or got a newer version with a relay update, written once into the history."""

    def log(name: str, what: str, version: int) -> None:
        _log(root, "relay:admin", what, {"id": f"skill:admin:{name}", "name": name, "version": version})

    return log


def _seen(args, root: Path) -> int:
    """OK on the note (or `orch skills seen`): the shared skills taken here now count as seen. Only a person: the
    note is for them, a helper must not clear it."""
    who = _actor(getattr(args, "by", None))
    if _a_helper_runs_this() or not who.startswith("human:"):
        raise Refused("Only a person marks new skills as seen: the note is for them.")
    changes.look(root, _arrival_logger(root))
    found = changes.mark_seen(root)
    if found:
        with contextlib.suppress(OSError, Refused):
            _log(root, who, "seen", {"id": changes.TARGET, "name": "shared skills"})
    n = len(found)
    text = f"Marked {n} new or changed shared skill{'s' if n != 1 else ''} as seen." if n else "Nothing new to see."
    return _emit(args, {"seen": [c["name"] for c in found]}, text)


def _a_helper_runs_this() -> bool:
    """Like the core (addons.py, cli_config._actor): a helper tool in the environment counts as a helper,
    whatever --by says."""
    if os.environ.get("ORCH_RUN") or os.environ.get("ORCH_AGENT"):
        return True
    try:
        from orch import tickets

        return bool(tickets.agent_tool())
    except Exception:  # noqa: BLE001  no core to ask: only the environment above
        return False


def _history(root: Path) -> list[dict]:
    try:
        lines = (root / HISTORY).read_text(encoding="utf-8-sig", errors="replace").splitlines()[-200:]
    except (OSError, ValueError):  # a damaged line is skipped below, never a crash
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out[::-1]


def _past(root: Path) -> list[dict]:
    """Older changes in the rules log's form (oldest first, at most 500)."""
    out = []
    for r in reversed(_history(root)):
        at = str(r.get("at") or "")
        if not at:
            continue
        out.append(
            {
                "at": at if at.endswith("Z") else at.replace("+00:00", "Z"),
                "what": _rule_what(
                    r.get("what"), r.get("name") or r.get("item"), str(r.get("item") or "").split(":", 1)[0]
                ),
                "by": str(r.get("who") or "agent:unknown"),
            }
        )
    return out[-500:]


def _now_line(root: Path) -> str:
    data = model.build(root)
    total = off = 0
    for kind in KIND_WORD:
        for it in data.get(kind, []):
            total += 1
            off += 0 if it.get("on") else 1
    line = f"{total} skills and logins; "
    return line + (f"{off} turned off." if off else "none turned off.")


def _emit(args, data, text: str) -> int:
    print(json.dumps(data, ensure_ascii=False) if args.json else text)
    return 0


def _file_trouble(e: OSError) -> str:
    """One plain sentence for a file orch could not read or change."""
    from orch.errors import disk_full

    if full := disk_full(e):  # the core's sentence: no other program is in the way
        return str(full)
    what = f" {Path(str(e.filename)).name}" if e.filename else ""
    why = e.strerror or type(e).__name__
    return (
        f"orch could not read or change the file{what} ({why}). Close any program that has it open, check that"
        " you may change it, then try again."
    )


def _fail(args, msg: str) -> int:
    if args.json:
        print(json.dumps({"error": msg}, ensure_ascii=False))
    else:
        print(f"Refused: {msg}", file=sys.stderr)
    return 2


def _list_text(data: dict) -> str:
    lines = []
    for kind, word in KIND_WORD.items():
        lines.append(f"{word}:")
        for it in data[kind]:
            state = "on" if it["on"] else "off"
            extra = f" ({it['note']})" if it.get("note") else ""
            look = f"  needs a look: {'; '.join(it['problems'])}" if it["problems"] else ""
            lines.append(f"  {it['id']}  {state}{extra}{look}")
        if not data[kind]:
            lines.append("  (none)")
    lines.append("Next: orch skills off <id>  (or on <id>)")
    return "\n".join(lines)


def _turn(args, root: Path, on: bool) -> int:
    who = _actor(args.by)
    if _a_helper_runs_this() or not who.startswith("human:"):
        raise Refused("Only a person turns things on or off here. Ask the person to use the switch on the Skills page.")
    target = args.target.strip()
    if not TARGET.fullmatch(target):
        raise Refused("Name the item by its id from orch skills list, e.g. skill:orch:orch-hello.")
    res = model.turn(root, target, on, who=who)
    it = res["item"]
    if res["changed"]:
        _log(root, who, "on" if on else "off", it)
        text = f"{it['name']} is {'on' if on else 'off'} in this workspace." + (
            f" {it['note']}." if it.get("note") else ""
        )
        text += " Helpers notice from their next start."
    else:
        text = f"{it['name']} was already {'on' if on else 'off'}. Nothing changed."
    return _emit(args, {"item": it, "changed": res["changed"], "next": text}, text)


def _save(args, root: Path) -> int:
    """`act save --value=<revision> -- <edit id>`, the text as JSON on stdin: only a person, from the page."""
    from . import edit

    who = _actor(args.by)
    if _a_helper_runs_this() or not who.startswith("human:"):
        raise Refused("Only a person edits skills and instructions here, on the Skills page.")
    doc = edit.read_input(sys.stdin.buffer)
    names = model.orch_names(model.build(root))
    try:
        res = edit.save(root, args.target, args.value or "", doc, who, names)
    except edit.Stale as e:
        if hand := getattr(args, "hand", None):
            hand(e)
        if args.json:
            print(json.dumps({"error": str(e), "revision": e.now, "changed_by": "someone else"}, ensure_ascii=False))
        else:
            print(f"Refused: {e}", file=sys.stderr)
        return 2
    if res["changed"]:
        try:
            _log(root, who, "edited", res["item"])
        except (OSError, Refused):  # the file is saved; a history line that cannot be written must not hide that
            pass
        text = f"Saved {res['item']['name']}. A copy of the old version is kept. Helpers read it from their next start."
    else:
        text = f"Nothing changed in {res['item']['name']}."
    return _emit(args, {**res, "next": text}, text)


def _other(args, root: Path) -> int:
    target = args.target.strip()
    if not TARGET.fullmatch(target):
        raise Refused("Name the item by its id from orch skills list, e.g. skill:admin:team-style.")
    who = _actor(args.by)
    if args.cmd != "check" and (_a_helper_runs_this() or not who.startswith("human:")):
        raise Refused("Only a person removes or brings back a shared skill. Ask the person to use the Skills page.")
    res = model.act(root, args.cmd, target)
    if res["changed"] and args.cmd != "check":
        _log(root, who, args.cmd, res["item"])
    return _emit(args, res, res["next"])


def _apps(args, root: Path) -> int:
    """Apps in Chat for one service (ORCH-4673). The target carries the code of the addresses the person looked at:
    a yes never covers an address that came since."""
    who = _actor(args.by)
    if _a_helper_runs_this() or not who.startswith("human:"):
        raise Refused("Only a person says which apps show in Chat. Ask the person to use the Skills page.")
    m = APP_TARGET.fullmatch(args.target.strip())
    if not m:
        raise Refused("That is not something Skills can change. Reload the page and try again.")
    from orch import mcpapps

    name, on = m[1], args.cmd == "apps-on"
    try:
        changed = mcpapps.allow_server(root, name, on, who, m[2])
    except mcpapps.Refused as e:
        raise Refused(str(e)) from None
    if changed:
        _log(root, who, args.cmd, {"id": f"service:workspace:{name}", "name": name, "kind": "service"})
    text = f"Apps from {name} show in Chat without asking." if on else f"Chat asks before it shows an app from {name}."
    return _emit(args, {"changed": changed, "next": text}, text)


def _person(args) -> str:
    who = _actor(args.by)
    if _a_helper_runs_this() or not who.startswith("human:"):
        raise Refused("Only a person deletes, restores or makes skills here. Ask the person to use the Skills page.")
    return who


def _delete(args, root: Path) -> int:
    who = _person(args)
    target = args.target.strip()
    if not TARGET.fullmatch(target):
        raise Refused("Name the skill by its id from orch skills list, e.g. skill:workspace:weekly-report.")
    res = model.delete(root, target, who)
    it, row = res["item"], res["bin"]
    _log(root, who, "delete", it)
    place = "every workspace on this computer" if it["where"] == "mine" else "this workspace"
    text = f"{it['name']} is in the bin; helpers in {place} no longer see it. Undo: orch skills restore {row['id']}"
    if row.get("note"):
        text += f" ({row['note']})"
    return _emit(args, {"item": it, "bin": row, "changed": True, "next": text}, text)


def _restore(args, root: Path) -> int:
    """A bin entry goes back where it was; a removed shared skill (a skill id) comes back through _other."""
    target = args.target.strip()
    if not skill_bin.BIN_TARGET.fullmatch(target):
        if TARGET.fullmatch(target):
            return _other(args, root)
        raise Refused(
            "Name the bin entry by its id from orch skills bin, e.g. bin:workspace:20261120T120000Z-x-a1b2c3, "
            "or a removed shared skill by its id from orch skills list."
        )
    who = _person(args)
    res = model.restore(root, target, who)
    _log(root, who, "restore", res["item"])
    text = f"{res['item']['name']} is back where it was. Helpers see it from their next start."
    return _emit(args, {**res, "changed": True, "next": text}, text)


def _new(args, root: Path) -> int:
    who = _person(args)
    name = args.target.strip()
    if name.startswith("skill:workspace:"):  # the page names it like an item
        name = name.split(":", 2)[2]
    res = model.new_skill(root, name, who.split(":", 1)[1])
    _log(root, who, "new", res["item"])
    text = f"Made the draft skill {name} in .agents/skills/{name}/SKILL.md. Fill in its description and steps."
    return _emit(args, {**res, "changed": True, "next": text}, text)


def _bin_text(rows: list[dict]) -> str:
    if not rows:
        return "The bin is empty."
    lines = []
    for r in rows:
        state = "" if r["can_restore"] else f"  ({r.get('why', 'cannot be restored now')})"
        lines.append(f"  {r['id']}  {r['name']} from {r['from']}, deleted {r['at']} by {r['by']}{state}")
    return "In the bin (nothing is removed by itself):\n" + "\n".join(lines) + "\nNext: orch skills restore <id>"


def _checkup_run(root: Path, verb: str, target: str | None) -> dict:
    """One `orch skills checkup <verb>`; Refused in plain words."""
    try:
        if verb == "done":
            return cc.done(root)
        if verb == "propose":
            try:
                draft = json.loads(target if target is not None else sys.stdin.read(1_000_000))
            except ValueError:
                raise cc.CheckupError("The proposal is not valid JSON.", "invalid") from None
            return cc.propose(root, draft)
        if verb in ("start", "list"):
            return cc.start(root) if verb == "start" else cc.listing(root)
        if verb == "weekly":
            return cc.weekly(root, target == "on")
        do = {
            "show": cc.show,
            "test": cc.run_test,
            "accept": cc.accept,
            "rollback": cc.rollback,
            "reject": cc.reject,
        }
        return do[verb](root, target)
    except cc.CheckupError:
        raise
    except OSError:  # a read-only or locked folder: a plain refusal, never a traceback
        raise cc.CheckupError(
            "The .orch/insights folder cannot be written; make it writable and try again.", "not_available"
        ) from None
    except ValueError:  # an unreadable file there; never reported as a bad proposal
        raise cc.CheckupError(
            "A file in .orch/insights cannot be read; check it and try again.", "not_available"
        ) from None


_PERSON_DECIDES = ("accept", "rollback", "reject", "weekly")  # a helper reads, tests and proposes, nothing else


def _only_a_person(args) -> None:
    if _a_helper_runs_this() or not _actor(getattr(args, "by", None)).startswith("human:"):
        raise Refused("Only a person decides about a health check. Ask the person to use the Skills page.")


def _checkup(args, root: Path) -> int:
    """`orch skills checkup <verb>` and `orch skills propose` (a health check's helper sends one proposal)."""
    verb = args.verb if args.cmd == "checkup" else "done" if args.done else "propose"
    if verb in _PERSON_DECIDES:
        _only_a_person(args)
    target = args.draft if verb == "propose" else getattr(args, "state", None) or getattr(args, "id", None)
    try:
        res = _checkup_run(root, verb, target)
    except cc.CheckupError as e:
        if hand := getattr(args, "hand", None):
            hand(e)
        print(json.dumps({"error": str(e), "code": e.code}) if args.json else f"Refused: {e}")
        return 2
    print(json.dumps(res, ensure_ascii=False) if args.json else json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def _health_act(args, root: Path) -> int:
    """A click on the Health check card, run by the dashboard as the person."""
    _only_a_person(args)
    t, verb = args.target or "", HEALTH[args.verb]
    ok = {"start": t == "health", "weekly": t in ("on", "off")}.get(verb, bool(checkup.PROPOSAL.fullmatch(t)))
    if not ok:
        raise Refused("That is not something Skills can change. Reload the page and try again.")
    try:
        res = _checkup_run(root, verb, t)
    except cc.CheckupError as e:
        raise Refused(str(e)) from None
    changed = res.get("result") != "busy"
    return _emit(args, {"changed": changed}, "Done." if changed else "A health check is already running.")


def _loop(args, root: Path) -> int:
    from . import server, service

    cmd = args.cmd
    if cmd == "run":
        import signal

        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        print(f"orch skills for {root.name} started {model.now()}", flush=True)
        page = server.serve_in_background(root, args.port or service.preferred_port())
        port = page.server_address[1] if page else None
        if page is None:
            print("The Skills page could not start: no free port.", flush=True)
        nonce = service.announce(root, port)
        try:
            while True:  # the page is the only job; it reads on demand
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            if page:
                page.shutdown()
            service.forget(root, nonce)
        return 0
    if cmd == "start":
        try:
            pid = service.start(root)
        except RuntimeError as e:
            raise Refused(str(e)) from None
        url = service.page_url(root)
        data = {"running": True, "pid": pid, **({"url": url} if url else {})}
        return _emit(args, data, f"Skills is running: {url}" if url else f"Skills is running (pid {pid}).")
    if cmd == "stop":
        try:
            res = service.stop(root)
        except RuntimeError as e:  # it is ours and still runs: orch stop keeps its record (ORCH-3361)
            _emit(args, {"stopped": False, "error": str(e)}, str(e))
            return 1
        if res in ("stopped", "not running"):
            return _emit(
                args,
                {"stopped": res == "stopped"},
                "Skills stopped." if res == "stopped" else "Skills was not running.",
            )
        note = (
            "A file in .orch/run/skills/ names a process that is not the Skills page; nothing was stopped."
            if res == "not verified"
            else res
        )
        return _emit(args, {"stopped": False, "note": note}, note)
    pid = service.running_pid(root)
    data = {"running": bool(pid), "pid": pid}
    url = service.page_url(root) if pid else None
    if url:
        data["url"] = url
    print(
        json.dumps(data)
        if args.json
        else (f"Skills is running (pid {pid})." if pid else "Skills is not running. Start it: orch start.")
    )
    return 0 if pid else 1


def run(args) -> int:
    root = _root(args.dir)
    if args.cmd == "list":
        data = model.build(root)
        return _emit(args, data, _list_text(data))
    if args.cmd == "rules":
        if args.what == "now":
            print(json.dumps({"line": _now_line(root)}, ensure_ascii=False))
        else:
            print(json.dumps(_past(root), ensure_ascii=False))
        return 0
    if args.cmd == "history":
        rows = _history(root)
        text = "\n".join(
            f"{r.get('at')}  {r.get('name')}: "
            + (HISTORY_WORD.get(r.get("what"), f"turned {r.get('what')}"))
            + f" (by {str(r.get('who', '')).split(':', 1)[-1]})"
            for r in rows
        )
        return _emit(args, {"history": rows}, text or "No changes yet.")
    if args.cmd == "needs":
        rows = changes.needs_rows(root, _arrival_logger(root)) + checkup.needs_rows(root)
        return _emit(args, rows, "\n".join(f"{r['title']}: {r['text']}" for r in rows) or "Nothing new.")
    if args.cmd in ("checkup", "propose"):
        return _checkup(args, root)
    if args.cmd == "seen":
        return _seen(args, root)
    if args.cmd in ("on", "off"):
        return _turn(args, root, args.cmd == "on")
    if args.cmd == "bin":
        with skill_bin.locked(root):
            skill_bin.recover(root)
        rows = skill_bin.rows(root)
        return _emit(args, {"bin": rows}, _bin_text(rows))
    if args.cmd == "delete":
        return _delete(args, root)
    if args.cmd == "restore":
        return _restore(args, root)
    if args.cmd == "new":
        return _new(args, root)
    if args.cmd in APP_VERBS:
        return _apps(args, root)
    if args.cmd in OTHER:
        return _other(args, root)
    return _loop(args, root)


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orch skills")
    ap.add_argument("--dir", default=os.environ.get("ORCH_ROOT", "."))
    sub = ap.add_subparsers(dest="cmd", required=True)

    def p(name, **kw):
        s = sub.add_parser(name, **kw)
        s.add_argument("--json", action="store_true")
        return s

    p("list", help="everything helpers get here, with ids")
    p("history", help="who turned on, off, edited, removed, deleted, restored or made what")
    p("bin", help="deleted skills that can be restored")
    p("needs", help=argparse.SUPPRESS)
    s = p("seen", help="mark the new and changed shared skills as seen")
    s.add_argument("--by")
    for name in VERBS:
        s = p(name, help=f"turn one item {name} in this workspace")
        s.add_argument("target")
        s.add_argument("--by")
    for name, words in zip(
        OTHER,
        (
            "remove a shared skill from this workspace",
            "put one bin entry or a removed shared skill back",
            "ask the helper tool which connected services need a sign-in",
        ),
        strict=True,
    ):
        s = p(name, help=words)
        s.add_argument("target", metavar="id")
        s.add_argument("--by")
    for name, words in zip(
        BIN_VERBS,
        ("move one workspace or computer skill to the bin", "make a draft skill in .agents/skills"),
        strict=True,
    ):
        s = p(name, help=words)
        s.add_argument("target", metavar="name" if name == "new" else "id")
        s.add_argument("--by")
    check = sub.add_parser("checkup", help="the health check: a helper reads the last 30 days and proposes fixes")
    check = check.add_subparsers(dest="verb", required=True)
    for verb in ("start", "list", "show", "test", "accept", "rollback", "reject", "weekly"):
        s = check.add_parser(verb)
        s.add_argument("--json", action="store_true")
        if verb == "weekly":
            s.add_argument("state", choices=("on", "off"))
        elif verb not in ("start", "list"):
            s.add_argument("id")
    s = p("propose", help="a health check's helper sends one proposal (JSON)")
    what = s.add_mutually_exclusive_group()
    what.add_argument("--draft")
    what.add_argument("--done", action="store_true", help="the check is finished, also with nothing to propose")
    s = p("act", help=argparse.SUPPRESS)
    s.add_argument("verb")
    s.add_argument("target")
    s.add_argument("--by")
    s.add_argument("--value", help=argparse.SUPPRESS)
    s = p("rules", help=argparse.SUPPRESS)
    s.add_argument("what", choices=("now", "past"))
    s = p("run", help=argparse.SUPPRESS)
    s.add_argument("--port", type=int, default=None, help=argparse.SUPPRESS)
    for name in ("start", "stop", "status"):
        p(name)
    args = ap.parse_args(argv)
    args.json = bool(getattr(args, "json", False)) or "--json" in (argv if argv is not None else sys.argv)
    args.hand = lambda e: _hand(e, ap, argv)  # for the refusals printed further down
    try:
        if args.cmd == "act" and args.verb == "save":  # Edit on the page: the text comes on stdin
            return _save(args, _root(args.dir))
        if args.cmd == "act":  # the page's clicks, run by the dashboard as the person
            if args.value is not None:
                raise Refused(f"Skills' '{args.verb}' takes no value.")
            if args.verb == "seen":  # OK on the note of new and changed shared skills
                if args.target != changes.TARGET:
                    raise Refused("That is not something Skills can change. Reload the page and try again.")
                args.cmd = "seen"
                return run(args)
            if args.verb in HEALTH:
                return _health_act(args, _root(args.dir))
            if args.verb not in VERBS + OTHER + BIN_VERBS + APP_VERBS:
                raise Refused(f"Skills has no '{args.verb}' action.")
            t = args.target or ""
            ok = {
                "restore": skill_bin.BIN_TARGET.fullmatch(t) or TARGET.fullmatch(t),
                "new": NEW_TARGET.fullmatch(t),
                "apps-on": APP_TARGET.fullmatch(t),
                "apps-off": APP_TARGET.fullmatch(t),
            }.get(args.verb, TARGET.fullmatch(t))
            if not ok:
                raise Refused("That is not something Skills can change. Reload the page and try again.")
            args.cmd = args.verb
        return run(args)
    except Refused as e:
        _hand(e, ap, argv)
        return _fail(args, str(e))
    except BrokenPipeError:  # the reader went away (orch ... | head): as before
        raise
    except OSError as e:  # a file another program holds, or one orch may not change: one sentence, no traceback (R8.4)
        return _fail(args, _file_trouble(e))
