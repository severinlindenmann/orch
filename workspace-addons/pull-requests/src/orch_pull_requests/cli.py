"""orch pull-requests queue add|list|remove|run, needs, health, tend, failed-checks, helper-stopped, daily-summary, manager-look, start|stop|status (contract: contracts/addons/pull-requests/README.md)."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from orch.plainargs import PlainParser

from . import store
from .picture import block_now, block_text, picture
from .store import FINISHED, MERGED, Refused

POLL_SECS = 15
START_WAIT = 8  # seconds "Start it again" waits for the runner to live
START_STAYS = 2  # seconds it must then stay: one with no gh or no sign-in ends in the first moments
QUEUE_GOES_ON = "The merge queue still merges what is in line. To hold it too: orch pause"
LOOK_EVERY = 4  # `--wait` asks GitHub itself every LOOK_EVERY polls (a minute) whether a waiting one merged


def _root(start: str | None) -> Path:
    p = Path(start or ".").absolute()
    for q in (p, *p.parents):
        if (q / ".orch").is_dir():
            return q
    raise Refused("No orch workspace here. Run orch init first, or go to your workspace folder.")


# Who a person at this computer is recorded as: orch core's rule (orch.personid, ORCH-3473); the copy below only
# serves an install without the core next to it.
def login_actor(user) -> str:
    """`human:<computer login>` cleaned to the core's rule (umlauts kept), never empty."""
    try:
        from orch import personid
    except ImportError:
        name = re.sub(r"[^\w.@'-]", "_", user if isinstance(user, str) else "")[:64]
        return "human:" + (name or "user")
    return personid.login_actor(user)


def _actor() -> str:
    agent = os.environ.get("ORCH_AGENT")
    if agent or os.environ.get("ORCH_RUN"):
        return "agent:" + (re.sub(r"[^A-Za-z0-9_.@-]", "_", agent or "helper")[:64] or "helper")
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    return login_actor(user)


def _ticket(root: Path, ref: str | None) -> str | None:
    """The ticket id."""
    if not ref:
        return None
    from orch import tickets

    return tickets.load(root, tickets.resolve(root, ref.strip()))["id"]


def _person_merges(root: Path, gh, url: str, old: dict | None) -> bool:
    """A Merge card is open for this pull request: the queue may run its full check, and only that (ORCH-6658).
    Refused when a group of its own was green on the commit it has now: the card is all that is left."""
    from .runner import _card_checked, _proof_key, merge_cards, pr_key

    cards = merge_cards(root)
    if cards is None:
        raise Refused("The tickets could not be read; not queued.")
    card = cards.get(pr_key(url))
    if not card:
        return False
    if old and old.get("proved") and old.get("state") in FINISHED:
        v = gh.pr(url)
        if v is None:
            raise Refused(f"GitHub did not show {url}; try again in a minute.")
        if old["proved"] == _proof_key(v.get("baseRefName"), v.get("headRefOid")):
            _card_checked(root, url, v.get("headRefOid"), _say)  # a card that missed it says so now
            raise Refused(
                f"{url} was checked green in its own queue group already. A person merges it with the "
                f"Merge card on {card}; not queued."
            )
    return True


def _had_card(root: Path, url: str) -> bool:
    """orch made a Merge card for it while the sandbox was on: the queue only checks it (ORCH-6686)."""
    from orch import startnote

    from .runner import pr_key

    return pr_key(url) in startnote.carded(root)


# -- the runner process ------------------------------------------------------------------------------------
def _runner_lock(root: Path) -> Path:
    return store.folder(root) / "runner.lock"


def runner_alive(root: Path) -> bool:
    from orch import procs

    lock = _runner_lock(root)
    try:
        holder = (lock / "owner").read_text(encoding="utf-8")
    except OSError:
        try:  # just made, owner not written yet; an old one without owner is a runner that died at its start
            return time.time() - lock.stat().st_mtime < store.STALE_SECS
        except OSError:
            return False
    return not procs.owner_dead(holder)


def without_runner(root: Path) -> int:
    """How many pull requests are in line while no runner is alive (0: the queue is fine)."""
    n = sum(1 for x in store.read(root) if x.get("state") in (store.WAITING, store.RUNNING))
    return 0 if n and runner_alive(root) else n


def _hold_runner(root: Path) -> bool:
    lock = _runner_lock(root)
    lock.parent.mkdir(parents=True, exist_ok=True)
    return store.take_lock(lock, store.STALE_SECS)


def start_runner(root: Path) -> None:
    """Start `queue run` in the background unless one runs. Its output goes to runner.log."""
    if runner_alive(root):
        return
    from orch import procs

    d = store.folder(root)
    d.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, "-I", "-P", "-m", "orch_pull_requests", "queue", "run", "--root", str(root)]
    store.rotate_log(d / "runner.log")
    with open(d / "runner.log", "a", encoding="utf-8") as log:
        # background_popen_kwargs sets stdin and the own session (or the hidden Windows console): never pass them here too
        try:
            # ORCH-2409: the core's one door for a long-running start (never from inside background work)
            procs.service_start(
                root,
                argv,
                start=subprocess.Popen,
                cwd=root,
                stdout=log,
                stderr=log,
                **procs.background_popen_kwargs(),
            )
        except procs.NotStarted as e:  # inside orch's own background work: the next queue command starts it
            log.write(f"The runner was not started. {e}\n")


def _github():
    from .github import GitHub

    return GitHub()


def _say(text: str) -> None:
    """One line of runner.log, with the local day and time on every line of it."""
    at = time.strftime("%d.%m %H:%M:%S")
    print("\n".join(f"{at} {line}" for line in str(text).splitlines() or [""]), flush=True)


def _run(root: Path) -> int:
    from .group import Git
    from .runner import LOOK_SECS, Runner

    folder = store.folder(root)
    ran = False
    while _hold_runner(root):
        ran = True
        new_code = False
        store.set_gave_up(root, False)
        try:
            r = Runner(root, _github(), lambda repo: Git(folder, repo), log=_say, side=LOOK_SECS)
            r.run()
            new_code = r.new_code
            if getattr(r, "gave_up", False):  # before the lock is free: the watcher must not start one again
                store.set_gave_up(root, True)
        finally:
            store._drop_lock(_runner_lock(root))
        if new_code:  # this process still has the old code loaded: a new process takes over the line
            start_runner(root)
            return 0
        if getattr(r, "gave_up", False):  # a fault that stays: never taken up again by itself (ORCH-2372)
            return 1
        # looked at only once the lock is free (ORCH-3817): an add that came while the lock was still ours saw a
        # runner and started none, so the line is read again here and this process takes the lock back for it
        if not r.has_work():
            other = len(store.waiting(root))
            _say(
                f"Nothing waits for this runner; {other} wait for a runner on the GitHub login that added them."
                if other
                else "Nothing waits in the merge queue."
            )
            return 0
    if not ran:
        print("The merge queue runs already.")
    return 0


# -- a check that blocks the queue (ORCH-3947) ---------------------------------------------------------------
def blocking(root: Path, rows: list[dict] | None = None) -> list[dict]:
    """The blocks that hold groups back now, of repositories and base branches with entries in line."""
    rows = store.read(root) if rows is None else rows
    open_at = {(r.get("repo"), r.get("base") or None) for r in rows if r.get("state") not in FINISHED}
    now = time.time()
    return [
        b for b in store.blocks(root)
        if open_at & {(b["repo"], b["base"]), (b["repo"], None)} and block_now([b], b["repo"], b["base"], now)
    ]  # fmt: skip


def needs_rows(root: Path) -> list[dict]:
    """`orch pull-requests needs --json` (contracts/needs.schema.json): one row per check that blocks the queue
    and per queue that stands still, and one for all the stuck pull request waits a person has to look at."""
    from . import standstill
    from .stuckwake import card_rows

    out = standstill.needs_rows(root)
    for b in blocking(root):
        key = re.sub(r"[^A-Za-z0-9_.:-]", ".", f"{b['repo']}:{b['base']}")[:180]
        since = str(b.get("since") or store.now())
        out.append({
            "id": f"pull-requests:blocked:{key}",
            "source": "pull-requests",
            "kind": "pull-requests:blocked",
            "ticket": None,
            "title": f"The merge queue of {b['repo']} is stopped"[:200],
            "text": (block_text(b)[0].upper() + block_text(b)[1:] + ".")[:500],
            "tone": "bad",
            "since": since if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", since) else store.now(),
            "cli": "orch pull-requests queue add <url of the fix> --first",
        })  # fmt: skip
    return out + _signin_rows(root) + card_rows(root)


def _signin_rows(root: Path) -> list[dict]:
    """Pull requests wait, no runner is alive and gh has no sign-in for the set login: a person signs in."""
    from . import signin

    waiting = store.waiting(root)
    if not waiting or runner_alive(root):
        return []
    want = signin.missing(root)
    if want is None:
        return []
    since = str(waiting[0].get("added") or "")
    return [{
        "id": "pull-requests:signin:queue",
        "source": "pull-requests",
        "kind": "pull-requests:signin",
        "ticket": None,
        "title": f"The merge queue needs the GitHub sign-in of {want}"[:200],
        "text": signin.missing_text(want)[:500],
        "tone": "bad",
        "since": since if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", since) else store.now(),
        "cli": "gh auth login",
    }]  # fmt: skip


# -- commands ----------------------------------------------------------------------------------------------
def _key(root: Path, tid: str) -> str:
    """The key people use (QE-1) for a ticket id; the id itself when the ticket cannot be read."""
    try:
        from orch import tickets

        return str(tickets.load(root, tid).get("key") or tid)
    except Exception:  # noqa: BLE001 - the key is only a label; the id is shown instead
        return tid


def _show(row: dict, root: Path | None = None, why: str | None = None) -> str:
    """One line of the list. why: the picture's words for an entry that waits, else the entry's own."""
    t = f"  [{_key(root, row['ticket']) if root else row['ticket']}]" if row.get("ticket") else ""
    return f"{row['state']:8} {row['url']}{t}  {why or row.get('why') or ''}"


def _merged_on_github(root: Path, url: str) -> None:
    """A waiting entry GitHub already shows merged ends merged (#1458): the runner only looks at the entries it
    takes, so a pull request merged past the queue would keep `--wait` waiting."""
    from .runner import end_merged

    try:
        v = _github().pr(url)
    except Refused:  # no gh: the runner says so; waiting goes on
        return
    if v is not None and v.get("state") == "MERGED":
        end_merged(root, url)


def _ahead(rows: list[dict], url: str) -> int:
    """How many unfinished entries stand before this pull request's entry in the line (not the ones behind it)."""
    open_rows = [r for r in rows if r.get("state") not in FINISHED]
    at = next((i for i, r in enumerate(open_rows) if r.get("url") == url), len(open_rows))
    return at


def _wait(root: Path, url: str, max_wait: float, json_out: bool) -> int:
    end = time.monotonic() + max_wait
    polls = 0
    while True:
        if polls % LOOK_EVERY == LOOK_EVERY - 1:
            row = store.find(store.read(root), url)
            if row is not None and row.get("state") == store.WAITING:
                _merged_on_github(root, url)
        polls += 1
        row = store.find(store.read(root), url)
        if row is None:
            print(f"{url} is not in the merge queue.")
            return 1
        if row.get("state") in FINISHED:
            if json_out:
                print(json.dumps(row))
            else:
                print(row.get("why") or row["state"])
            return 0 if row["state"] == MERGED else 1
        if not runner_alive(root):
            start_runner(root)
        if time.monotonic() > end:
            why = next((p["why"] for p in picture(root, runner_alive(root)) if p["url"] == url), "")
            print(f"{url} still waits in the merge queue ({why or row.get('why')}); stopped waiting.")
            return 1
        time.sleep(POLL_SECS)


def _tend(root: Path) -> dict:
    from . import switch
    from .github import GitHub

    return switch.tend(root, GitHub(), log=lambda s: print(s, flush=True), start=start_runner)


def _round(root: Path) -> None:
    """One round of the background watcher: read the linked pull requests (the Pull requests page and the live
    state on tickets), then the Merge when green and failed-checks round, then the Health card's checks and the
    daily summary card. A failed read never stops that round."""
    from . import daily, health, poll, signin

    try:
        signin.use(root, _github)  # after a restart gh may use another login than the set one (ORCH-6159)
    except Exception as e:  # noqa: BLE001 - no gh: the parts below say so
        print(f"Merge queue sign-in: {e.__class__.__name__}: {str(e)[:200]}", flush=True)
    try:
        got = poll.once(root)
        if got["refreshed"] or got["errors"] or got.get("skipped"):
            print(f"Pull requests: {json.dumps(got)}", flush=True)
    except Exception as e:  # noqa: BLE001 - one bad read never ends the round
        print(f"Pull requests: {e.__class__.__name__}: {str(e)[:200]}", flush=True)
    try:
        _watch_round(root)
    finally:  # last: a slow server never holds up a merge
        # health first: the daily card says its answers
        for name, part in (("Health", health.tend), ("Daily summary", daily.tend)):
            try:
                part(root, _github)
            except Exception as e:  # noqa: BLE001 - neither ends the round
                print(f"{name}: {e.__class__.__name__}: {str(e)[:200]}", flush=True)


def _page_cmd(args, root: Path) -> int:
    """poll, view, act refresh: the Pull requests page and the live pull request state on tickets."""
    from . import poll

    if args.cmd == "view":
        from .view import build

        print(json.dumps(build(root)))
        return 0
    if args.cmd == "poll":
        got = poll.once(root)
        n, m = len(got["repos"]), len(got["refreshed"])
        text = f"Read {n} repositor{'y' if n == 1 else 'ies'}; {m} ticket{'' if m == 1 else 's'} updated."
        if got.get("skipped"):
            text = got["skipped"]
        for repo, why in got["errors"].items():
            text += f"\n{repo}: {why}"
        print(json.dumps(got) if args.json else text)
        return 0
    want = args.target.upper()
    ts = poll.tickets(root)
    if ts is None:
        raise Refused("Could not read the ticket list. Try again in a minute.")
    t = next(
        (x for x in ts if x["id"] == args.target or str(x.get("key") or "").upper() == want),
        None,
    )
    if t is None:
        raise Refused(f"There is no ticket {args.target}.")
    print(json.dumps(poll.refresh_one(root, t, os.environ.get(poll.CACHED_ENV) == "1")))
    return 0


def _queue_set(args, root: Path, size: int | None, check: str | None) -> int:
    """`orch pull-requests queue set [--max-group N] [--group-check github|shadow|local]` (ORCH-5019): how many
    pull requests go into one queue group and how a group is checked. A person's choice; without a value it
    only says how it is set. The Merge queue card of the add-on's Settings page runs the same through
    `act group-size|group-check`."""
    from . import settings

    changed = False
    if size is not None or check is not None:
        _person_only(getattr(args, "by", None))
        changed = settings.set_queue(root, size, check)
    q = settings.queue(root)
    if size is None and check is None:
        nxt = "Change it with: orch pull-requests queue set --max-group <1-20> --group-check <github|shadow|local>"
    else:
        nxt = "Saved. It counts from the next group." if changed else "Already like that. Nothing changed."
    if args.json:
        print(json.dumps({**q, "changed": changed, "next": nxt}))
    else:
        print(f"{settings.queue_text(q)}\n{nxt}")
    return 0


def _person_only(by: str | None) -> None:
    """The merge queue's settings are a person's: a helper is refused whatever --by says."""
    from orch import tickets

    who = tickets.current_actor(by) if by else _actor()
    if os.environ.get("ORCH_RUN") or tickets.agent_tool() or not who.startswith("human:"):
        raise Refused(
            "Only a person changes the merge queue's settings. Ask the user to do it on the Pull requests "
            "add-on's Settings page, or to run: orch pull-requests queue set"
        )


def _start_again(args, root: Path) -> int:
    """`act start-queue`: "Start it again" on the Pull requests page (ORCH-6915). It says yes only once the runner
    lives (or has nothing left to do), so the page drawn after the click shows a queue that runs."""
    from . import signin

    want = signin.missing(root) if without_runner(root) else None
    if want:  # it would end at once
        raise Refused(signin.missing_text(want))
    start_runner(root)
    end = time.monotonic() + START_WAIT
    while without_runner(root) and time.monotonic() < end:
        time.sleep(0.1)
    if not without_runner(root):
        time.sleep(START_STAYS)
    if without_runner(root):
        raise Refused("The merge queue did not start. Ask a helper in Chat to look why.")
    said = "The merge queue runs again."
    print(json.dumps({"started": True, "next": said}) if args.json else said)
    return 0


def _act_queue(args, root: Path) -> int:
    """`act start-queue`, and the settings card's two controls: `act group-size -- <1-20>` and
    `act group-check -- <github|shadow|local>`."""
    if args.verb == "start-queue":
        return _start_again(args, root)
    if args.verb == "group-size":
        if not re.fullmatch(r"[0-9]{1,2}", args.target):
            raise Refused("Pick a number from 1 to 20 for the pull requests in one group.")
        return _queue_set(args, root, int(args.target), None)
    return _queue_set(args, root, None, args.target)


def _checks_tend(root: Path) -> dict:
    from . import checks
    from .github import GitHub

    return checks.tend(root, GitHub(), log=lambda s: print(s, flush=True))


def _watch_round(root: Path) -> None:
    """One minute of the watcher: Merge when green, then (when turned on) the failed checks, then the stuck
    waits (ORCH-6171). A failure of one part never skips another."""
    from . import checks, stuckwake

    err = None
    try:
        _tend(root)
    except Exception as e:  # noqa: BLE001 - raised again after the other parts ran
        err = e
    if checks.is_on(root):
        try:
            _checks_tend(root)
        except Exception as e:  # noqa: BLE001
            err = err or e
    try:  # last: the two above tell a helper first, and their wake counts (stuckwake.note)
        got = stuckwake.run(root)
        if got["woke"]:
            print(
                f"Pull requests that cannot merge: woke the helper of {', '.join(got['woke'])}.", flush=True
            )
    except Exception as e:  # noqa: BLE001
        err = err or e
    if err is not None:
        raise err


def _checks_cmd(args, root: Path) -> int:
    """failed-checks on|off|status|tend: rerun a cancelled or timed-out job once, wake the helper on a failure."""
    from . import checks

    def say(data: dict, text: str) -> None:
        print(json.dumps(data) if args.json else text, flush=True)

    if args.state in ("on", "off"):
        on = checks.set_on(root, args.state == "on")
        say(
            {"on": on},
            "Failed checks: on. A cancelled or timed-out job is run again once; a real failure wakes the "
            "ticket's helper. The Merge when green watcher does it every minute (orch pull-requests start)."
            if on
            else "Failed checks: off.",
        )
        return 0
    if args.state == "tend":
        got = _checks_tend(root)
        if not got["on"]:
            say(got, "Failed checks is off: nothing done. Turn it on: orch pull-requests failed-checks on")
            return 0
        say(got, f"Failed checks: {len(got['reran'])} job(s) run again, {len(got['woke'])} helper(s) woken.")
        return 0
    on = checks.is_on(root)
    say({"on": on}, "Failed checks: on." if on else "Failed checks: off.")
    return 0


def _stopped_cmd(args, root: Path) -> int:
    """helper-stopped on|off|status: a ready pull request a helper left open goes into the merge queue."""
    from . import switch

    if args.state in ("on", "off"):
        on = switch.set_stopped(root, args.state == "on")
    else:
        on = switch.stopped_is_on(root)
    text = (
        "Helper stopped: on. When no helper works on a ticket, its pull requests that are ready to merge go into "
        "the merge queue (the Merge when green watcher, every minute)."
        if on
        else "Helper stopped: off."
    )
    print(json.dumps({"on": on}) if args.json else text, flush=True)
    return 0


def _daily_cmd(args, root: Path) -> int:
    """daily-summary on|off|status: one summary card on Review a day, after 07:00."""
    from . import daily

    if args.state == "on":
        from orch import managerrights, managerservice, tickets

        by = tickets.acting_by(args)
        if managerservice.is_on(root):  # it is then what the Manager may do alone: the owner's choice
            managerrights.owner_only(root, by)
        elif not by.startswith("human:"):  # it would be on Alone once the Manager is turned on
            raise tickets.Refused(
                "Only a person turns the daily summary on. Ask them with a card they run in one click: "
                'orch ask <ticket> "Turn on the daily summary?" --run "orch pull-requests daily-summary on"'
            )
    on = daily.set_on(root, args.state == "on") if args.state in ("on", "off") else daily.is_on(root)
    text = (
        "Daily summary: on. Once a day after 07:00 one card on Review: merged pull requests, open tickets and "
        "health (the background service makes it, orch start)."
        if on
        else "Daily summary: off."
    )
    print(json.dumps({"on": on}) if args.json else text, flush=True)
    return 0


def _switch_cmd(args, root: Path) -> int:
    """tend, start, stop, status, watch: the Merge when green switch and its background watcher."""
    from . import service

    def say(data: dict, text: str) -> None:
        print(json.dumps(data) if getattr(args, "json", False) else text, flush=True)

    if args.cmd == "watch":
        return service.watch(root, lambda: _round(root), log=lambda s: print(s, flush=True))
    if args.cmd == "tend":
        got = _tend(root)
        n = len(got["added"])
        say(
            got,
            f"Merge when green: {n} pull request(s) put in the merge queue, {len(got['removed'])} taken out.",
        )
        return 0
    if args.cmd == "start":
        pid = service.start(root)
        say({"running": True, "pid": pid}, f"Merge when green watcher runs (pid {pid}).")
        return 0
    if args.cmd == "stop":
        stopped = service.stop(root)
        got = {"stopped": stopped}
        text = "Merge when green watcher stopped." if stopped else "It was not running."
        # the runner is no service and works on (it holds a checked group); the stop of a restart needs no word
        if os.environ.get("ORCH_SERVICE_RESTART") != "1" and store.needs_runner(root) and runner_alive(root):
            got["warning"] = QUEUE_GOES_ON
            text += f" {QUEUE_GOES_ON}"
        say(got, text)
        return 0
    pid = service.running_pid(root)
    say(
        {"running": bool(pid), **({"pid": pid} if pid else {})},
        f"Running (pid {pid})." if pid else "Not running.",
    )
    return 0 if pid else 1


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def main(argv: list[str] | None = None) -> int:
    p = PlainParser(prog="orch pull-requests")
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("queue", help="the merge queue").add_subparsers(dest="sub", required=True)
    a = q.add_parser("add", help="put a pull request in the merge queue")
    a.add_argument("url")
    a.add_argument("--ticket")
    a.add_argument(
        "--check-only", action="store_true", help="run the full check, never merge: a person merges it"
    )
    a.add_argument(
        "--first", action="store_true",
        help="it fixes the red base branch: ahead of the line, alone, also while the base branch is red",
    )  # fmt: skip
    a.add_argument(
        "--on-click", metavar="COMMIT",
        help="a person's Merge click on this commit: put it in line only when merging it now would throw away "
        "a group being checked (orch asks this itself before the click merges)",
    )  # fmt: skip
    a.add_argument("--wait", action="store_true", help="wait until it is merged or left the queue")
    a.add_argument("--max-wait", type=float, default=240, help="minutes (with --wait)")
    a.add_argument("--json", action="store_true")
    ls = q.add_parser("list", help="what waits and what happened lately")
    ls.add_argument("--json", action="store_true")
    ne = sub.add_parser(
        "needs", help="what needs a person: a blocked merge queue, pull requests that wait for you"
    )
    ne.add_argument("--json", action="store_true")
    he = sub.add_parser("health", help="the Health card on Home: relay, publish, the checks and the queue")
    he.add_argument("--json", action="store_true")
    q.add_parser("snapshot", help="read the queue and its base branches without contacting GitHub")
    qs = q.add_parser(
        "set", help="how many pull requests go into one group and how a group is checked (a person's choice)"
    )
    qs.add_argument("--max-group", type=int, metavar="N", help="pull requests in one group, 1 to 20")
    qs.add_argument("--group-check", metavar="HOW", help="github, shadow (both, GitHub decides) or local")
    qs.add_argument("--by", help="who asked")
    qs.add_argument("--json", action="store_true")
    au = q.add_parser(
        "audit",
        help="merges past the queue, times it stood still, check runs per merge, minutes to merged, the busiest hour and group start to merged, for the last hours",
    )
    au.add_argument("--hours", type=float, default=14, help="how far back (default 14: one night)")
    au.add_argument("--json", action="store_true")
    q.add_parser("base-check", help="exit 1 when the checks after merging failed twice in a row")
    q.add_parser("standstill", help="exit 1 when pull requests wait and nothing was merged for 90 minutes")
    gt = q.add_parser(
        "local-checks",
        help="the local check: side by side with GitHub (same verdict?) and minutes from built to merged",
    )
    gt.add_argument("--last", type=int, default=20, help="local groups counted (default 20)")
    gt.add_argument("--hours", type=float, help="only the last so many hours (default: everything written)")
    gt.add_argument("--json", action="store_true")
    rm = q.add_parser(
        "remove",
        help="take a pull request out (one being checked cancels its group; to add work, wait for the verdict)",
    )
    rm.add_argument("url")
    q.add_parser(
        "check", help="exit 1 when pull requests wait and no runner is alive (the check after an update)"
    )
    r = q.add_parser("run", help="the runner (add starts it by itself)")
    r.add_argument("--root", help=argparse.SUPPRESS)
    t = sub.add_parser("tend", help="Merge when green: one pass over the switched-on tickets")
    t.add_argument("--json", action="store_true")
    for name, text in (
        ("start", "start the Merge when green watcher"),
        ("stop", "stop it"),
        ("status", "is it running?"),
    ):
        sub.add_parser(name, help=text).add_argument("--json", action="store_true")
    for name, text in (("poll", "read the linked pull requests now"), ("view", "the Pull requests page")):
        sub.add_parser(name, help=text).add_argument("--json", action="store_true")
    ac = sub.add_parser(
        "act",
        help="the pages' clicks: Refresh on a ticket (run through orch, which writes), the merge queue's",
    )
    ac.add_argument("verb", choices=["refresh", "group-size", "group-check", "start-queue"])
    ac.add_argument("--by", help="who asked (recorded on the ticket by orch)")
    ac.add_argument("--json", action="store_true")
    ac.add_argument("target", help="ticket id or key; for the Merge queue card its new value")
    fc = sub.add_parser(
        "failed-checks", help="rerun a cancelled or timed-out job once, wake the helper on a failure"
    )
    fc.add_argument("state", nargs="?", choices=("on", "off", "status", "tend"), default="status")
    fc.add_argument("--json", action="store_true")
    hs = sub.add_parser(
        "helper-stopped", help="a ready pull request a helper left open goes into the merge queue by itself"
    )
    hs.add_argument("state", nargs="?", choices=("on", "off", "status"), default="status")
    hs.add_argument("--json", action="store_true")
    ds = sub.add_parser("daily-summary", help="one summary card on Review a day, after 07:00")
    ds.add_argument("state", nargs="?", choices=("on", "off", "status"), default="status")
    ds.add_argument("--json", action="store_true")
    ds.add_argument("--by", help="who turns it on or off")
    ml = sub.add_parser("manager-look", help="what the Manager's tasks of this add-on find (JSON)")
    ml.add_argument("task", choices=("health", "daily"))
    w = sub.add_parser("watch")  # hidden: no help= keeps it out of the --help list
    w.add_argument("--root", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    try:
        root = _root(getattr(args, "root", None))
        if args.cmd == "act" and args.verb != "refresh":
            return _act_queue(args, root)
        if args.cmd in ("poll", "view", "act"):
            return _page_cmd(args, root)
        if args.cmd == "failed-checks":
            return _checks_cmd(args, root)
        if args.cmd == "helper-stopped":
            return _stopped_cmd(args, root)
        if args.cmd == "manager-look":
            from . import daily, health

            rows = health.problems(root) if args.task == "health" else daily.today(root, _github)
            print(json.dumps({"found": [{"key": k, "line": line} for k, line in rows]}, ensure_ascii=False))
            return 0
        if args.cmd == "daily-summary":
            return _daily_cmd(args, root)
        if args.cmd == "needs":
            got = needs_rows(root)
            print(json.dumps(got) if args.json else "\n".join(f"{r['title']}: {r['text']}" for r in got)
                  or "No pull request needs you.")  # fmt: skip
            return 0
        if args.cmd == "health":
            from . import health

            got = health.view(root)
            text = "\n".join(
                [*(c["label"] for c in got["blocks"][0]["items"]), *filter(None, [got.get("notice")])]
            )
            print(json.dumps(got) if args.json else text)
            return 0
        if args.cmd != "queue":
            return _switch_cmd(args, root)
        if args.sub == "run":
            return _run(root)
        if args.sub == "check":
            waiting = without_runner(root)
            if waiting:
                print(f"{waiting} pull requests wait and no merge queue runner is running.")
                from . import signin

                want = signin.missing(root)
                if want:
                    print(signin.missing_text(want))
                return 1
            print("The merge queue runner is fine.")
            return 0
        if args.sub == "snapshot":
            from . import settings

            try:
                entries = [
                    {k: row[k] for k in ("url", "state", "ticket", "added", "ended") if k in row}
                    for row in store.read(root, strict=True, require_file=True)
                ]
            except (OSError, UnicodeError, Refused):
                entries = None
            print(json.dumps({"bases": settings.bases(root), "entries": entries}))
            return 0
        if args.sub == "set":
            return _queue_set(args, root, args.max_group, args.group_check)
        if args.sub == "list":
            rows = store.read(root)
            stopped, alive = blocking(root, rows), runner_alive(root)
            waits = picture(root, alive, rows)
            if args.json:
                got = {"entries": rows, "running": alive, "blocked": stopped, "waits": waits}
                print(json.dumps(got, indent=1))
            elif not rows:
                print("The merge queue is empty.")
            else:  # what waits, and the last 50 that ended (the file keeps more for the audit)
                why = {p["url"]: p["why"] for p in waits}
                done = [x for x in rows if x.get("state") in FINISHED]
                shown = done[-50:] + [x for x in rows if x.get("state") not in FINISHED]
                print(
                    "\n".join(
                        _show(x, root, None if x.get("state") in FINISHED else why.get(x["url"]))
                        for x in rows
                        if x in shown
                    )
                )
                for b in stopped:  # last, where it is seen first in a terminal (ORCH-3947)
                    print(f"{b['repo']}: {block_text(b)[0].upper()}{block_text(b)[1:]}.")
            return 0
        if args.sub == "standstill":
            from . import standstill

            code, line = standstill.check(root)
            print(line)
            return code
        if args.sub == "base-check":
            from . import basecheck

            code, line = basecheck.check(root, _github)
            print(line)
            return code
        if args.sub == "audit":
            from . import audit

            if args.hours <= 0:
                raise Refused("--hours is a number of hours above 0.")
            report = audit.run(root, _github(), args.hours)
            print(json.dumps(audit.as_json(report), indent=1) if args.json else audit.text(report))
            return 0
        if args.sub == "local-checks":
            from . import localcheck, settings

            if args.hours is not None and args.hours <= 0:
                raise Refused("--hours is a number of hours above 0.")
            got = localcheck.summary(root, max(1, args.last), args.hours)
            got["group_check"] = settings.group_check(root)
            print(
                json.dumps(got, indent=1)
                if args.json
                else f"Groups are checked: {got['group_check']}.\n" + localcheck.text(got)
            )
            return 0
        if args.sub == "remove":
            if store.remove(root, args.url, _actor()):
                row = store.find(store.read(root), store.canonical(args.url)) or {}
                if row.get("leave"):
                    print(
                        f"Noted: {args.url} is being checked with its group. The group ends within about a minute, "
                        "it leaves the merge queue, and the others are checked again from the start. If the group "
                        "merges at this very moment, it is merged with it. To add work, push and add it again; next "
                        "time wait for the verdict, so no group is cancelled."
                    )
                    return 0
                print(f"Taken out of the merge queue: {args.url}")
                return 0
            raise Refused(f"{args.url} does not wait in the merge queue.")
        from .runner import _release_fix, admit, move_clicked_up

        url = store.canonical(args.url)
        ticket = _ticket(root, args.ticket)
        if args.on_click:
            from . import click

            line = click.take(root, _github(), url, ticket, _actor(), args.on_click, runner_alive(root))
            if line:
                start_runner(root)  # it may have ended in the meantime: one in line never waits for nobody
            print(
                json.dumps({"taken": bool(line), "line": line})
                if args.json
                else line or "Not taken: merge it now."
            )
            return 0
        old = store.find(store.read(root), url)
        person = _person_merges(root, _github(), url, old) or args.check_only or _had_card(root, url)
        seen = {} if old and old.get("state") not in FINISHED else admit(root, _github(), url)
        if person:
            seen["check_only"] = True
        # a release keeper's red-run fix goes first by itself (ORCH-1023)
        first = args.first or _release_fix(root, ticket)
        moved = bool(
            first and old and old.get("state") == store.WAITING and not old.get("first")
        )  # --first on an entry already in line moves it to the front (ORCH-391)
        row, new = store.add(root, url, ticket, _actor(), first=first, move=True, **seen)
        was = None if new or not old else old.get("ticket")
        move_clicked_up(root, _github())  # a person said Merge on it already: it goes next (ORCH-6107)
        start_runner(root)
        if not args.wait:
            ahead = _ahead(store.read(root), url)
            if args.json:
                print(json.dumps({**row, "new": new, "ahead": ahead, "moved": moved}))
            else:
                where = "Added to" if new else "Moved to the front of" if moved else "Already in"
                other = was and row["ticket"] != was  # it goes to the ticket named now (#5784)
                now = f" Its ticket is {_key(root, ticket)} now." if other else ""
                only = " It is only checked there; a person merges it." if person else ""
                print(f"{where} the merge queue: {url} ({ahead} ahead of it).{now}{only}")
            return 0
        return _wait(root, url, args.max_wait * 60, args.json)
    except Refused as e:
        _hand(e, p, argv)
        print(str(e), file=sys.stderr)
        if getattr(args, "json", False):  # the add-on CLI contract: with --json the refusal is on stdout too
            print(json.dumps({"error": str(e)}))
        return 2
    except Exception as e:  # the core's Refused (ticket not found ...) is plain words too
        if e.__class__.__name__ == "Refused":
            _hand(e, p, argv)
            print(str(e), file=sys.stderr)
            if getattr(args, "json", False):  # the same contract as above: the refusal is on stdout too
                print(json.dumps({"error": str(e)}))
            return 2
        raise
