"""orch sends a waiting build ticket to a spare computer by itself (ORCH-5363; owner's answer on its q1: build
tickets that would otherwise wait in line here).

Off until `.orch/config.toml` names the sign-in the helper gets there (and a spare computer is on the list of
`orch.spare`):

    [spare]
    key = "<name in this workspace's key store>"   the helper tool's sign-in for a spare computer
    account = "<label in Usage>"                    whose limit is checked before each start
    project = "<folder>"                            only in a workspace of several projects
    base = "<branch>"                               the work starts from its newest commit on origin; the pull
                                                    request goes into it

After each dispatcher pass `offer` picks at most ONE ticket and starts this module for it in the background,
so the pass never waits for a network. The ticket is one the dispatcher itself may start, its kind is a bug or
a feature, and it waits because every place here is taken or this computer is busy; never while automation is
paused or the weekly budget asks for fewer helpers. The background process checks the account and the room
before it claims anything; without room nothing is written on the ticket and the next try is NO_ROOM_S later.
A ticket goes to a spare computer once: what is left after that is done here.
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

from orch import brake, config, dispatcher, keystart, procs, runs, spare, statefile, tickets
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


def settings(root: Path) -> dict | None:
    """The [spare] table, or None while it names no key and account (then orch sends nothing by itself)."""
    try:
        raw = config.read(root).get("spare")
    except (Refused, OSError):
        return None
    if not isinstance(raw, dict):
        return None
    out = {k: raw.get(k) for k in ("key", "account", "project", "base")}
    if not all(isinstance(out[k], str) and out[k].strip() for k in ("key", "account")):
        return None
    for k in ("key", "project", "base"):
        if out[k] is not None and not (isinstance(out[k], str) and _NAME.match(out[k])):
            return None
    return out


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
        raise Refused("No sign-in for spare computers is set ([spare] in .orch/config.toml).")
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
