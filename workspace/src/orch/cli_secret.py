"""Secret commands: changes and direct delivery to child commands."""

import argparse
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path

from orch import home as orch_home
from orch import keystore, renew, secretrun, secretscan, term, tickets
from orch.errors import Refused, SecretFound

SUBCOMMANDS = ("env", "file", "exec", "list", "get", "add", "remove", "profile", "scan")
# one line each for `orch secret --help` (ORCH-6741); the group itself stays out of `orch --help`
HELP = {
    "env": "run a command with a profile's keys as environment variables",
    "file": "run a command with a profile's keys as files",
    "exec": "run one of the fixed commands of a profile",
    "list": "the keys of this workspace, never their values",
    "get": "print one key of a profile, when the profile allows it",
    "add": "keep a new key (a person only)",
    "remove": "remove a key (a person only)",
    "profile": "say which command gets which keys",
    "scan": "look for keys in a text before you send it",
}
PROFILE_HELP = {
    "set": "make or change a profile",
    "get-enable": "let `orch secret get` print this profile's keys",
    "get-disable": "stop `orch secret get` for this profile",
    "agents-enable": "let helpers use this profile",
    "agents-disable": "stop helpers from using this profile",
    "remove": "remove a profile",
    "ticket-remove": "take a ticket away from this profile",
    "ticket-add": "let one more ticket use this profile",
}


def add_parsers(sub, common) -> None:
    def parser(parent, name, help=argparse.SUPPRESS):  # noqa: A002
        return parent.add_parser(name, parents=[common], help=help)

    commands = parser(sub, "secret").add_subparsers(dest="sub")
    for name in SUBCOMMANDS:
        p = parser(commands, name, HELP[name])
        if name in ("env", "file", "exec"):
            p.add_argument("profile")
            p.add_argument("rest", nargs=argparse.REMAINDER)
        elif name == "scan":
            p.add_argument("file", nargs="?", type=Path, help="a file to scan (default: the text on stdin)")
        elif name == "get":
            p.add_argument("profile")
            p.add_argument("key")
        elif name in ("add", "remove"):
            p.add_argument("name")
            if name == "add":
                p.add_argument("--type", required=True, choices=keystore.TYPES)
                p.add_argument("--file", type=Path)
                p.add_argument("--ticket")  # person: keep it as a key for this ticket's helper (ORCH-3003)
        elif name == "profile":
            actions = p.add_subparsers(dest="profile_action", required=True)
            for action, said in PROFILE_HELP.items():
                q = parser(actions, action, said)
                q.add_argument("name")
                if action in ("ticket-remove", "ticket-add"):
                    q.add_argument("ticket")
                if action == "set":
                    for option in ("env", "files", "set", "run", "skill", "extra", "ticket"):
                        q.add_argument("--" + option, action="append", default=[])
                    q.add_argument(
                        "--real-home", action="store_true"
                    )  # person: the command may see your home
                    q.add_argument("--any-command", action="store_true")  # person: no fixed form needed


def _agent(root, args, profile, mode, words) -> bool:
    """True when the caller is an agent: an agent tool in the environment, or --by agent:..."""
    return bool(tickets.agent_tool() or str(getattr(args, "by", None) or "").startswith("agent:"))


def _pairs(items):
    result = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep or name in result:
            raise Refused("Refused: give each variable once as NAME=VALUE.")
        result[name] = value
    return result


def _file_bytes(path):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise Refused("Refused: the key file must be a regular file, not a link.")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > keystore.FILE_MAX:
                raise Refused("Refused: the key file must be a regular file of at most 1 MB.")
            value = stream.read(keystore.FILE_MAX + 1)
        if len(value) > keystore.FILE_MAX:
            raise Refused("Refused: a key file can be at most 1 MB.")
        return value
    except OSError:
        raise Refused("Refused: could not read the key file.") from None


def set_agents(root, name: str, on: bool, who: str) -> bool:
    """`orch secret profile agents-enable|agents-disable <name>` for other parts of orch (the Skills page).
    True when the switch changed; Refused when there is no such profile."""
    profiles = keystore.read_profiles(root)
    if name not in profiles:
        raise Refused(f"Refused: there is no profile named {name}.")
    if bool(profiles[name].get("agents_may_env") is True) == on:
        return False
    action = "agents-enable" if on else "agents-disable"
    _change_profile(root, argparse.Namespace(name=name, profile_action=action), who)
    return True


def _a_helper_env() -> bool:
    """A helper tool or an orch run in the environment: never a person's click, whatever `who` says."""
    return bool(os.environ.get("ORCH_RUN") or os.environ.get("ORCH_AGENT") or tickets.agent_tool())


def helper_profile_name(key: str) -> str | None:
    """The profile name a key gets when a person lets helpers use it with one click (MGMT-137):
    google-sa.json -> google-sa-json. None when no usable name comes out of it."""
    name = re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]", "-", key.lower())).strip("-")
    name = re.sub(r"^[^a-z]+", "", name)[:32].rstrip("-")
    if keystore.env_denied(helper_variable(key), "env"):  # PATH, LD_PRELOAD...: never a helper's variable
        return None
    return name if keystore.PROFILE_RE.match(name) else None


def helper_variable(key: str) -> str:
    """The variable helpers find the key in: teams-webhook -> TEAMS_WEBHOOK (KEY_ in front when it would start
    with a digit)."""
    var = env_name(key)
    return var if keystore.ENV_RE.match(var) else "KEY_" + var


def helper_profile(key: str, type_: str | None, skills: list[str] | tuple = ()) -> dict:
    """The profile that lets helpers use `key` in any command: a key file comes as a file path in the
    variable (`orch secret file`), every other key as the value in it (`orch secret env`)."""
    var = helper_variable(key)
    prof: dict = {"allow_get": False, "agents_may_env": True}
    if type_ == "key-file":
        prof.update(env={}, files={var: key}, extra=[var])
    else:
        prof["env"] = {var: key}
    named = [x for x in dict.fromkeys(skills) if keystore.SKILL_RE.match(x)][:16]
    if named:
        prof["skills"] = named
    return prof


def let_helpers_use_key(root, key: str, who: str, skills: list[str] | tuple = ()) -> dict:
    """One click on the Skills page (MGMT-137): a stored key (the admin's from the relay, or this workspace's)
    that no profile uses gets its own profile with helper use on, so a shared skill that needs it works with
    no terminal command. A person's action only (the caller checked). Returns {"profile", "variable", "mode"};
    Refused when the key is not stored, already in a profile, or its name is taken by another profile."""
    if not str(who).startswith("human:") or _a_helper_env():
        raise Refused("Refused: only a person lets helpers use a key, on the Skills page.")
    name = helper_profile_name(key)
    if name is None:
        raise Refused(f"Refused: orch cannot make a profile name from the key name {key}.")
    with orch_home._key_lock(orch_home.key_dir(root)):
        stored = {k["name"]: k for k in keystore.list_keys(root) if k.get("state") != keystore.NEEDS_REENTRY}
        if key not in stored:
            raise Refused(f"Refused: there is no key named {key}.")
        profiles = keystore.read_profiles(root)
        using = sorted(
            p
            for p, v in profiles.items()
            if key in {*v.get("env", {}).values(), *v.get("files", {}).values()}
        )
        if using:
            raise Refused(
                f"Refused: the profile {using[0]} already uses {key}. Turn that one on for helpers."
            )
        if name in profiles:
            raise Refused(f"Refused: there is already a profile named {name} for other uses.")
        prof = helper_profile(key, stored[key].get("type"), skills)
        profiles[name] = prof
        keystore.write_profiles(root, profiles)
    secretrun.record_change(root, "profile.set", name, who)
    secretrun.record_change(root, "profile.agents_enable", name, who)
    var = next(iter(prof.get("files") or prof["env"]))
    return {"profile": name, "variable": var, "mode": "file" if prof.get("files") else "env"}


def _ticket_id(root, ref) -> str:
    """The id of an existing ticket (a key like DM1-12 works too), or Refused."""
    tid = tickets.resolve(root, ref)
    if (
        not isinstance(tid, str)
        or not keystore.TICKET_RE.match(tid)
        or not tickets.ticket_path(root, tid).exists()
    ):
        raise Refused(f"Ticket {ref} doesn't exist. Run `orch ticket list` to see your tickets.")
    return tid


def env_name(name: str) -> str:
    """The variable a key kept for a ticket is handed in: teams-webhook -> TEAMS_WEBHOOK."""
    return re.sub(r"[^A-Za-z0-9_]", "_", name).upper()


def _only_hands_the_key(profile: dict, name: str, var: str) -> bool:
    """The form keep_for_ticket makes: the key `name` in `var` (or its file path there) and no own command."""
    kept = {sect: profile[sect] for sect in ("env", "files") if profile.get(sect)}
    return kept in ({"env": {var: name}}, {"files": {var: name}}) and not profile.get("run")


def _with_ticket(root, profiles: dict, name: str, tid: str) -> dict:
    """`profile ticket-add`: the profile `name`, limited to tickets, for one more of them. It only gets the
    ticket: its keys, its command and its switches stay as the person set them (helper use that is off stays
    off). The one repair: a key file kept as a plain variable, which every run refuses (#6083)."""
    profile = profiles[name]
    if "tickets" not in profile:
        raise Refused(f"Refused: the profile {name} is not limited to tickets, so there is nothing to add.")
    more = {**profile, "tickets": list(dict.fromkeys([*profile["tickets"], tid]))}
    var = env_name(name)
    if profile.get("env") and _only_hands_the_key(profile, name, var) and _key_type(root, name) == "key-file":
        put_right = _kept_profile(profiles, name, var, tid, "key-file")
        more = {**put_right, "agents_may_env": profile.get("agents_may_env") is True}
    return more


def _kept_profile(profiles: dict, name: str, var: str, tid: str, type_: str | None) -> dict:
    """The profile `name` widened to `tid`, or Refused when that name is taken by a profile for other uses.
    A key file comes as a file path in the variable (`files`, #6083), every other key as its value (`env`)."""
    file = type_ == "key-file"
    hand = {"files": {var: name}, "extra": [var]} if file else {"env": {var: name}}
    profile = profiles.get(name)
    if profile is None:
        return {**hand, "allow_get": False, "agents_may_env": True, "tickets": [tid]}
    if "tickets" not in profile or not _only_hands_the_key(profile, name, var):
        raise Refused(
            f"Refused: there is already a profile named {name} for other uses. Choose another name."
        )
    rest = {k: v for k, v in profile.items() if k not in ("env", "files", "extra")}
    return {
        **rest,
        **hand,  # the kind the key has now: a profile made for another kind is put right
        "tickets": list(dict.fromkeys([*profile["tickets"], tid])),
        "agents_may_env": True,
    }


def _key_type(root, name: str) -> str | None:
    """The kind of the key helpers get under `name` (this workspace's, else the shared one)."""
    return next(
        (k["type"] for k in keystore.list_keys(root) if k["name"] == name and k["state"] != "shadowed"), None
    )


def _keep_check(root, name: str, ticket: str, type_: str | None) -> tuple[str, str]:
    """Every check of keep_for_ticket, writing nothing: (ticket id, variable) or Refused."""
    tid = _ticket_id(root, ticket)
    if not keystore.PROFILE_RE.match(name):
        raise Refused(
            "Refused: a key kept for a ticket needs a name of lower-case letters, digits and dashes "
            "(at most 32), such as teams-webhook."
        )
    var = env_name(name)
    if keystore.env_denied(var, "files" if type_ == "key-file" else "env"):
        raise Refused(f"Refused: {var} is a variable orch does not hand keys in. Choose another name.")
    _kept_profile(keystore.read_profiles(root), name, var, tid, type_)
    return tid, var


def keep_for_ticket(root, name: str, ticket: str, who: str) -> dict:
    """Make or widen the profile `name` so the helper of `ticket` may use the key `name` in any command
    (`orch secret env <name> -- <command>`, value in <NAME>; a key file: `orch secret file`, its path in
    <NAME>): `tickets` holds the ticket, agents_may_env on. A person's action only (the caller checked).
    Returns {"profile", "variable", "ticket"}."""
    type_ = _key_type(root, name)
    tid, var = _keep_check(root, name, ticket, type_)
    with orch_home._key_lock(orch_home.key_dir(root)):
        profiles = keystore.read_profiles(root)
        profiles[name] = _kept_profile(profiles, name, var, tid, type_)
        keystore.write_profiles(root, profiles)
    secretrun.record_change(root, "profile.ticket_add", name, who)
    return {"profile": name, "variable": var, "ticket": tid}


def keep_new_key(root, name: str, type_: str, value, ticket: str, who: str, *, fresh: bool = False) -> dict:
    """Store `value` as the key `name` and keep it for `ticket`'s helper (keep_for_ticket). One lock over
    check, store, profile and rollback: no other writer slips in between. fresh=True (Keep it as a key on New
    ticket, ORCH-3022) refuses a name a key already has instead of replacing that key. A person's action
    only."""
    with orch_home._key_lock(orch_home.key_dir(root)):
        _keep_check(root, name, ticket, type_)  # every check before the key is stored
        names = {k["name"] for k in keystore.list_keys(root) if k["source"] == "workspace"}
        if fresh and name in names:
            raise Refused(f"Refused: there is already a key named {name}. Choose another name.")
        keystore.add(root, name, type_, value)
        try:
            return keep_for_ticket(root, name, ticket, who)
        except BaseException:
            if name not in names:  # only a key this call made; one that was there stays
                keystore.remove(root, name)
            raise


def _keeps_helper_use(old: dict | None, new: dict) -> bool:
    """`profile set` keeps helper use (MGMT-137) only when the profile was on and reaches no more than before:
    every variable it sets was set the same way before, its command is the same or none, the real home and
    any-command only when it had them, and no ticket limit dropped or widened. A person who widens a profile
    turns helper use on again on purpose."""
    if not old or old.get("agents_may_env") is not True:
        return False

    def keys(p):
        return {*(p.get("env") or {}).values(), *(p.get("files") or {}).values()}

    def pairs(p, sect):
        return set((p.get(sect) or {}).items())

    old_tickets, new_tickets = old.get("tickets"), new.get("tickets")
    return (
        keys(new) <= keys(old)
        and all(pairs(new, sect) <= pairs(old, sect) for sect in ("env", "files", "set"))
        and (not new.get("run") or new["run"] == old.get("run"))
        and all(not new.get(f) or old.get(f) is True for f in ("real_home", "any_command"))
        and set(new.get("extra") or []) <= set(old.get("extra") or [])
        # a ticket limit dropped or widened reaches more helpers (security review)
        and (old_tickets is None or (new_tickets is not None and set(new_tickets) <= set(old_tickets)))
    )


def _change_profile(root, args, who):
    """Returns the extra fields for the answer (the resolved command, warnings)."""
    name, action = args.name, args.profile_action
    extra: dict = {}
    with orch_home._key_lock(orch_home.key_dir(root)):
        profiles = keystore.read_profiles(root)  # a damaged file refuses here
        if action == "set":
            profile = {section: _pairs(getattr(args, section)) for section in ("env", "files", "set")}
            # helper use stays as the person set it (MGMT-137): set after agents-enable no longer turns it
            # off; printing the key (allow_get) is asked for again
            # (outside review): only while it reaches no more than before: no other key, no new command,
            # not the real home; else it goes off and the answer says so (decided below, once it is built)
            profile.update(allow_get=False, agents_may_env=False)
            secretrun.check_arguments(root, profile["set"].values())
            if args.real_home:
                profile["real_home"] = True
            if args.run:  # found once, here: stored as the real full path, never searched later
                path, warnings = secretrun.approve_program(root, args.run[0])
                profile["run"] = [path, *args.run[1:]]
                profile["kind"] = secretrun.program_kind(path)  # from the real file, not the name typed
                if args.any_command:
                    profile["any_command"] = True
                template = secretrun.command_template(profile)
                secretrun.check_arguments(root, args.run[1:], template, profile["files"])
                extra = {"command": path, **({"warnings": warnings} if warnings else {})}
            if args.skill:
                profile["skills"] = args.skill
            if args.extra:
                profile["extra"] = list(args.extra)
            if args.ticket:
                profile["tickets"] = list(dict.fromkeys(_ticket_id(root, t) for t in args.ticket))
            old = profiles.get(name)
            profile["agents_may_env"] = _keeps_helper_use(old, profile)
            if old and old.get("agents_may_env") is True and not profile["agents_may_env"]:
                extra.setdefault("warnings", []).append(
                    f"Helper use of {name} is off now: it names other keys or a new command. "
                    f"Turn it on again on the Skills page (Logins) or with "
                    f"orch secret profile agents-enable {name}."
                )
            profiles[name] = profile
        else:
            if action == "remove":
                if name not in profiles:
                    raise Refused(f"Refused: there is no profile named {name}.")
                del profiles[name]
            elif name not in profiles:
                raise Refused(f"Refused: there is no profile named {name}.")
            elif action == "ticket-remove":
                tid = tickets.resolve(root, args.ticket)
                kept = profiles[name].get("tickets")
                if kept is None or tid not in kept:
                    raise Refused(f"Refused: the profile {name} is not kept for {args.ticket}.")
                kept.remove(tid)  # an empty list: no helper may use it (never back to every helper)
                extra = {"ticket": tid}
            elif action == "ticket-add":  # a person only: one more ticket (also Undo of Remove, ORCH-3022)
                tid = _ticket_id(root, args.ticket)
                profiles[name] = _with_ticket(root, profiles, name, tid)
                extra = {"ticket": tid}
            else:
                flag = "allow_get" if action.startswith("get") else "agents_may_env"
                enabled = action.endswith("enable")
                profiles[name][flag] = enabled
        keystore.write_profiles(root, profiles)
    secretrun.record_change(root, "profile." + action.replace("-", "_"), name, who)
    if action in ("ticket-remove", "ticket-add"):
        ticket_line(root, extra.pop("ticket"), name, action == "ticket-add", who)
    return extra


def ticket_line(root, tid: str, name: str, kept: bool, who: str) -> None:
    """The ticket's own history says a key was kept for it or taken away (names only, ORCH-3022): the Keys row
    and the history agree, and the ticket changes, so every page reads its new Keys row. Best effort."""
    text = f"Kept {name} as a key for this ticket." if kept else f"Took the key {name} away from this ticket."
    try:
        tickets.log(root, tid, text, who)
    except (Refused, OSError):
        pass


def _typed_here(what: str, unseen: bool = False) -> None:
    """At a terminal these commands wait for typed text: say so (ORCH-6531)."""
    if term.is_terminal(sys.stdin):
        end = "Ctrl-Z and Enter" if sys.platform == "win32" else "Ctrl-D"
        quiet = " (it is not shown)" if unseen else ""
        print(f"Paste {what} here{quiet}, then press Enter and {end}.", file=sys.stderr, flush=True)


def _scan(args, root: Path) -> None:
    """`orch secret scan [file]`: a file or the text on stdin in, what looks like a secret out (kind and line,
    never the text)."""
    path = getattr(args, "file", None)
    if path is None:
        _typed_here("the text")
        data = sys.stdin.buffer.read(secretscan.MAX_BYTES + 1)
    else:
        try:
            folder = path.is_dir()
        except OSError:  # ORCH-5048: the text itself given as the file (too long for a name): never shown
            raise Refused(
                "That is not a file orch can read. Give a file, or pipe the text in: orch secret scan < file"
            ) from None
        if folder:  # before open: Windows answers a folder with PermissionError, not IsADirectoryError
            raise Refused(f"{path} is a folder. Give a file, or pipe the text in.")
        try:
            with path.open("rb") as f:
                data = f.read(secretscan.MAX_BYTES + 1)
        except OSError:
            raise Refused(f"Could not read {path}. Check the path and try again.") from None
    if secretscan.too_large(len(data)):
        err = Refused("The text is bigger than 1 MB. Scan it in smaller parts.")
        err.extra = {"code": "too_large"}
        raise err
    if not secretscan.stored_keys_readable(root):  # the explicit command stays strict
        why = secretscan.keys_unreadable_reason(root)
        err = Refused(f"Couldn't read your saved keys, so the scan could not finish: {why}")
        err.extra = {"code": "stored_keys_unreadable"}
        raise err
    found: list[dict] = []
    inside = False
    scanned = None  # the text the hits are in, for where on the line (ORCH-3556)
    diff = secretscan.diff_text(data)  # read per file, as the security review's first look does (ORCH-5842)
    if diff is not None:
        found, scanned = secretscan.find_in_diff(diff, root, whole=True), diff
    for blob, labels in secretscan.passes(data) if diff is None else ():
        # a PNG's proven pixel runs skip only the label rules
        scanned = blob.decode("utf-8", "replace")
        found = secretscan.find(scanned, root, labels=labels)
        if found:
            break
    if not found and diff is None:
        # then the one scan of file bytes a relay send and a publish upload run (ORCH-3718, R4.3): packed
        # files (zip, docx, gzip, tar) inside too, every encoding. The plain read above stays first and
        # stricter: this command is how a helper checks a text before it goes anywhere.
        try:
            found, inside = secretscan.scan_file(
                data, root, name=path.name if path is not None else None, strict=True
            )
            scanned = None if inside else data.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - a scan that cannot run is never a pass
            err = Refused("orch could not finish the scan, so nothing was found safe. Scan smaller parts.")
            err.extra = {"code": "scan_failed"}
            raise err from None
    if not found:
        print(json.dumps({"found": []}) if getattr(args, "json", False) else "No secrets found.")
        return
    text = secretscan.refusal(found, root, scanned)
    if inside and found[0]["kind"] != "keys-unreadable" and " on line " in text:
        text = text.replace(" on line ", " in a file inside it on line ", 1)
    # "could not compare with your saved keys" is no finding: the scan failed, and that counts
    could_not = any(f["kind"] == "keys-unreadable" for f in found)
    err = (Refused if could_not else SecretFound)(text)
    if len(found) > 1 and path is not None and not getattr(args, "json", False):
        err.hint = f"orch secret scan {shlex.quote(str(path))} --json"  # every place at once (ORCH-4719)
    err.extra = {"code": "refused", "found": found, **({"inside": True} if inside else {})}
    raise err


def dispatch(args, root: Path) -> bool:
    if args.cmd != "secret":
        return False
    action = args.sub
    if action in ("env", "file", "exec"):
        rest = args.rest[1:] if args.rest[:1] == ["--"] else args.rest
        code = secretrun.run(
            root,
            action,
            args.profile,
            rest,
            stdout=sys.stdout.buffer,
            stderr=sys.stderr.buffer,
            agent=_agent(root, args, args.profile, action, rest),
        )
        sys.stdout.flush()
        sys.stderr.flush()
        if code:
            raise SystemExit(code)
    elif action == "get":
        secretrun.get(
            root,
            args.profile,
            args.key,
            stdout_is_tty=term.is_terminal(sys.stdout),
            out=sys.stdout.buffer,
            agent=_agent(root, args, args.profile, "get", [args.key]),
        )
    elif action == "list":
        answer = secretrun.list_answer(root)
        if getattr(args, "json", False):
            print(json.dumps(answer))
        else:
            for item in answer["items"]:
                print(f"{item['name']}\t{item['type']}\t{item['source']}\t{item['state']}")
    elif action == "scan":
        _scan(args, root)
    elif action in ("add", "remove", "profile"):
        who = tickets.acting_by(args)
        lowering = action == "profile" and args.profile_action in (
            "get-disable",
            "agents-disable",
            "ticket-remove",
        )  # fmt: skip  (ticket-add widens: a person only)
        if not lowering:  # a helper may switch access off, never overwrite or remove a key or widen a profile
            renew.not_helper(who, renew.KEY_PERSON_ONLY)
        extra: dict = {}
        if action == "add":
            if args.file is not None and args.type != "key-file":
                raise Refused("Refused: --file is only for a key-file.")
            if args.file is not None:
                value = _file_bytes(args.file)
            else:
                with term.hidden(sys.stdin) as unseen:  # off before the line that asks, so no letter shows
                    _typed_here("the key", unseen)
                    if args.type == "key-file":
                        value = sys.stdin.buffer.read(keystore.FILE_MAX + 1)
                    else:
                        value = sys.stdin.read().removesuffix("\n").removesuffix("\r")
            if args.ticket is None:
                keystore.add(root, args.name, args.type, value)
            else:
                extra = keep_new_key(root, args.name, args.type, value, args.ticket, who)
        elif action == "remove":
            keystore.remove(root, args.name)
        else:
            extra = _change_profile(root, args, who)
        if getattr(args, "json", False):
            print(json.dumps({"ok": True, **extra}))
        else:
            if extra.get("variable"):
                mode, what = ("file", "file's path") if args.type == "key-file" else ("env", "value")
                print(
                    f"Done. Kept as a key for this ticket. Write [key {extra['profile']}] in the note; "
                    f"its helper uses it with: orch secret {mode} {extra['profile']} -- <command> "
                    f"(the {what} is in "
                    f"${extra['variable']})."
                )
            else:
                print("Done." + (f" Command: {extra['command']}" if extra.get("command") else ""))
            for w in extra.get("warnings", []):
                print("Note: " + w, file=sys.stderr)
    else:
        raise Refused("Choose an orch secret subcommand: " + ", ".join(SUBCOMMANDS) + ".")
    return True
