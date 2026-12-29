"""orch sends a waiting build ticket to a spare computer by itself (ORCH-5363; owner's answer on its q1: build
tickets that would otherwise wait in line here).

Off until a person at a terminal says which sign-in the helper gets there (and puts a computer on the list
of `orch.spare`): `python -m orch.spare use <key> <account>`. That choice is kept in `<orch
folder>/spare-signin.json`, keyed by the workspace's path like the permission mode, never in the workspace:
a helper that edits `.orch/config.toml`, or a cloned project, must not choose a key that leaves this
computer.

    key      its name in this workspace's key store: the helper tool's sign-in for a spare computer
    account  its label in Usage, whose limit is checked before each start
    project  the folder, only in a workspace of several projects
    base     the work starts from this branch's newest commit on origin; the pull request goes into it

After each dispatcher pass `offer` picks at most ONE ticket and starts this module for it in the background,
so the pass never waits for a network. The ticket is one the dispatcher itself may start, its kind is a bug or
a feature, and it waits because every place here is taken or this computer is busy; never while automation is
paused or the weekly budget asks for fewer helpers. The background process checks the account and the room
before it claims anything; without room nothing is written on the ticket and the next try is NO_ROOM_S later.
A ticket goes to a spare computer once: what is left after that is done here.

The person does the same on the dashboard (Settings > Spare computers, ORCH-6409). Off keeps the choice, so on
is one click again.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from orch import (
    addons,
    brake,
    config,
    dispatcher,
    keystart,
    keystore,
    msgtrust,
    procs,
    runs,
    spare,
    statefile,
    tickets,
)
from orch.errors import Refused

SCHEMA = "orch.spare-auto/1"
KINDS = ("bug", "small_bug", "feature", "small_feature")  # work that ends in commits; a draft needs answers
NO_ROOM_S = 600
LATER_S = 3600  # a ticket whose start failed lets the others go first
STARTING_S = 180  # the longest a start may take before the next ticket is offered
WEEK_MOST = 99.0  # percent of the account's week and 5 hours: a little is left for the helpers here
SHORT_MOST = 90.0
SENT_MOST = 1000
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+/-]{0,99}$")


def _file() -> Path:
    return addons.home() / "spare-signin.json"


def _clean(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    out = {k: raw.get(k) for k in ("key", "account", "project", "base")}
    if not all(isinstance(out[k], str) and out[k].strip() for k in ("key", "account")):
        return None
    for k in ("key", "project", "base"):
        if out[k] is not None and not (isinstance(out[k], str) and _NAME.match(out[k])):
            return None
    return out


def saved(root: Path) -> dict | None:
    """What a person chose for this workspace on this computer, also while it is switched off (`on` False).
    Anything unreadable is None."""
    try:
        doc = json.loads(_file().read_text(encoding="utf-8"))
    except (Refused, OSError, ValueError):
        return None
    raw = doc.get(config._perm_key(root)) if isinstance(doc, dict) else None
    clean = _clean(raw)
    return None if clean is None else {**clean, "on": raw.get("off") is not True}


def settings(root: Path) -> dict | None:
    """The choice orch sends with, or None (none made, or switched off: then orch sends nothing by itself)."""
    s = saved(root)
    return {k: s[k] for k in ("key", "account", "project", "base")} if s and s["on"] else None


def _require_token(root: Path, name: str) -> None:
    rows = [r for r in keystore.list_keys(root) if r["name"] == name]
    if not any(r.get("type") == "token" and r.get("state") != "shadowed" for r in rows):
        raise Refused(f"This workspace's key store has no token named {name}.")


def _write(root: Path, change) -> None:
    p = _file()
    with config._writing(p.with_name(f".{p.stem}.lock"), p):
        doc = config._read_for_write(p)
        entry = change(doc.pop(config._perm_key(root), None))
        if entry is not None:
            doc[config._perm_key(root)] = entry
        config._write_private(p, doc)


def _person(root: Path, key: str) -> None:
    """A person says yes: the signed-in dashboard page (which asked already), else a yes at the terminal,
    because the session there works without asking, whatever this workspace's permission mode is."""
    if msgtrust.require_person_via("choose the sign-in for spare computers", root):
        return
    print(
        f"orch will send waiting build tickets of {root} to your spare computers, with the key {key}. "
        "The helper there works without asking first and can read that key. Is that right? [y/N] ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise Refused("Not confirmed, so nothing changed.")


def choose(root: Path, choice: dict | None) -> None:
    """Save a person's choice and switch sending on; None switches it off (anyone may say that) and keeps the
    choice."""
    if choice is None:
        _write(root, lambda old: None if old is None else {**old, "off": True})
        return
    clean = _clean(choice)
    if clean is None:
        msgtrust.require_person("choose the sign-in for spare computers", root)
        raise Refused("Give the key's name, the account's label, and plain names for project and base.")
    _require_token(root, clean["key"])
    _person(root, clean["key"])
    entry = {**clean, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _write(root, lambda _old: entry)


def switch_on(root: Path) -> None:
    """Sending on again with the sign-in chosen before: a person's action, as choosing it was."""
    cfg = saved(root)
    if cfg is None:
        msgtrust.require_person("switch spare computers on", root)
        raise Refused("Choose the sign-in first.")
    _require_token(root, cfg["key"])
    _person(root, cfg["key"])

    def on(old: dict | None) -> dict:
        if not old or old.get("key") != cfg["key"]:  # changed while the person answered: not what they saw
            raise Refused("The sign-in changed just now. Look at it and switch on again.")
        return {k: v for k, v in old.items() if k != "off"}

    _write(root, on)


def account_hold(root: Path, label: str, now: float | None = None) -> str | None:
    """Why the account takes no session now, or None. Numbers nobody reports hold it: nobody watches there."""
    rows = [a for a in dispatcher.budget_accounts(root, now) if a.get("account") == label]
    if not rows:
        return f"how full the account {label} is cannot be read"
    for a in rows:
        week, short = dispatcher._num(a.get("week_used")), dispatcher._num(a.get("short_used"))
        if dispatcher.at_limit(a) or (week or 0) >= WEEK_MOST or (short or 0) >= SHORT_MOST:
            return f"the account {label} is at its limit"
    return None


# ------------------------------------------------------------------ what was tried


def _path(root: Path) -> Path:
    return runs.run_dir(root) / "spare-auto.json"


def _state(root: Path) -> dict:
    data = statefile.read_json(_path(root), {})
    sent, later = data.get("sent"), data.get("later")
    now = time.time()
    return {
        "schema": SCHEMA,
        "sent": [t for t in sent if isinstance(t, str)] if isinstance(sent, list) else [],
        "later": {
            t: u
            for t, u in (later.items() if isinstance(later, dict) else ())
            if (dispatcher._num(u) or 0) > now
        },
        "next": dispatcher._num(data.get("next")) or 0.0,
    }


def _note(
    root: Path, *, wait: float | None = None, sent: str | None = None, later: str | None = None
) -> None:
    """`wait`: seconds until the next offer. `sent`: this ticket had its turn on a spare computer.
    `later`: its start failed, so it is left out for LATER_S."""
    with procs.file_lock(runs.run_dir(root) / "spare-auto.lock"):
        s = _state(root)
        if wait is not None:
            s["next"] = time.time() + wait
        if sent and sent not in s["sent"]:
            s["sent"] = [*s["sent"], sent][-SENT_MOST:]
        if later:
            s["later"][later] = time.time() + LATER_S
        statefile.write_json(_path(root), s)


# ------------------------------------------------------------------ the dispatcher's side


def next_ticket(root: Path, skip=(), now: float | None = None) -> dict | None:
    """The first waiting ticket a spare computer may take now, or None. Files only, no network."""
    cfg = settings(root)
    if cfg is None or not spare.load()[0] or brake.paused(root) is not None:
        return None
    now = time.time() if now is None else now
    s = _state(root)
    if 0 < s["next"] - now <= NO_ROOM_S or account_hold(root, cfg["account"], now):
        return None
    for c in dispatcher.candidates(root):
        if c["ticket"] in skip or c["ticket"] in s["sent"] or c["ticket"] in s["later"]:
            continue
        kind = tickets.load(root, c["ticket"]).get("kind")
        if isinstance(kind, dict) and kind.get("name") in KINDS:
            return c
    return None


def offer(root: Path, skip=()) -> dict | None:
    """Start the background process for the next waiting ticket; the ticket, or None when there is none."""
    c = next_ticket(root, skip)
    if c is None:
        return None
    keystart.check_starter()  # as for every start on a key: never from inside a helper
    _note(root, wait=STARTING_S)
    log = runs.run_dir(root) / "spare" / f"{c['ticket']}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in ("ORCH_RUN", "ORCH_TICKET")}
    with log.open("ab") as out:
        subprocess.Popen(
            [sys.executable, "-I", "-P", "-m", "orch.spare_auto", str(root), c["ticket"]],
            cwd=root, stdout=out, stderr=out, env={**env, "ORCH_ROOT": str(root)},
            **procs.background_popen_kwargs(),
        )  # fmt: skip
    return c


# ------------------------------------------------------------------ the background process


def _room() -> str | None:
    """None when a spare computer has room now, else each one's reason."""
    computers, _ = spare.load()
    why = []
    for c in computers:
        no = spare.no_room(c, spare.look(c))
        if no is None:
            return None
        why.append(f"{c['name']}: {no}")
    return "; ".join(why) or "no spare computer is set up"


def send(root: Path, tid: str) -> int:
    from orch import adapters, spare_ticket

    cfg = settings(root)
    if cfg is None:
        raise Refused("No sign-in for spare computers is chosen (python -m orch.spare use).")
    held = account_hold(root, cfg["account"]) or _room()
    if held:
        _note(root, wait=NO_ROOM_S)
        raise Refused(f"Not started: {held}.")
    spec = adapters.load(adapters.chosen(root), root).get("spare")
    if not spec:
        _note(root, wait=NO_ROOM_S)
        raise Refused("This workspace's helper tool cannot run on a spare computer.")
    if not tickets.load(root, tid).get("checklist"):  # what the helper reports needs a task to stand on
        tickets.check_add(root, tid, "Do the job and test it", spare_ticket.BY)
    model = tickets.pick_model(root, tid, "orch")
    job = spare_ticket.Job(
        tid,
        [w.replace("{model}", model) for w in spec["argv"]],
        project=cfg["project"],
        base=cfg["base"],
        push=True,
        key=(spec["env"], cfg["key"]),
    )
    try:
        return spare_ticket.start(root, job, began=lambda: _note(root, wait=0, sent=tid))
    except runs.Busy:
        raise  # a helper here was quicker
    except Exception:
        if tid not in _state(root)["sent"]:  # no session began: no room after all, or this ticket cannot go
            _note(root, wait=NO_ROOM_S, later=tid)
        raise


def main(argv: list[str] | None = None) -> int:
    root, tid = sys.argv[1:] if argv is None else argv
    spare.stop_on_term()
    print(f"== {time.strftime('%Y-%m-%d %H:%M:%S')}", file=sys.stderr, flush=True)
    try:
        keystart.check_starter()
        return send(Path(root), tid)
    except (Refused, ValueError, OSError, json.JSONDecodeError) as e:
        with contextlib.suppress(OSError):
            spare.say(str(e))
        return spare.RC_HOLD


if __name__ == "__main__":
    sys.exit(main())
