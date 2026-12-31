"""Work that stopped short of its last step, as rows for `orch needs` (read-only):

- a ticket in Review whose pull request is open with every check passed, and no helper working on it
  (the helper left without merging);
- a live helper idle at its prompt with nothing running for IDLE_MINUTES, on a ticket that is not finished;
- a started ticket whose helper is gone with tasks still open, that asks and waits for nothing (ORCH-5709:
  the helper ended by itself, ended with an error or was killed; the ticket stood in To do and no list named
  it). Where the helper watcher runs it continues such a ticket by itself first (tend.py), then the row;
- a stuck ticket (ORCH-426), listed whether or not the ticket needs a person's review: a helper waiting on a
  person's OK on its screen (a permission) for PERMISSION_MINUTES, a step whose last FAILED_RUNS recorded
  checks failed, and a ticket in Review the Reviewer left for the person (it was not sure). STUCK_KINDS; the
  same rows go to the phone (phone_stuck.py).

GitHub is never asked while a command waits: `orch needs` reads the last look from a small file and, when
that is older than CHECK_EVERY, starts one detached look (`orch needs --look-at-pulls`). No gh, no login or
no network: no row, never an error.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from orch import addons, ghmerge, mergecards, mergequeue, procs, runs, runwatch, ticketindex
from orch.errors import Refused

IDLE_MINUTES = 10
PERMISSION_MINUTES = 2  # a permission prompt this long with nobody answering it: stuck
FAILED_RUNS = 2  # recorded checks in a row that failed on one step: stuck
STUCK_KINDS = ("helper:permission", "helper:failing", "reviewer:unsure")
CHECK_EVERY = 180  # seconds between two looks at one pull request
ASK_EVERY = 30  # seconds between two detached looks
MAX_PULLS = 10  # pull requests per look
FINISHED = ("review", "done", "dropped")
GONE = ("merged", "closed", "not found")
UNMERGED = "The pull request passed its checks but was not merged, and no helper is working on it."
# FX-04 (owner, 28 Nov): a pull request that only just passed its checks is still on its way in (the helper or
# the queue merges it within this time on a normal day): no row and no card until it is older than this.
UNMERGED_WAIT = 30 * 60  # seconds since its checks passed (a default, not a setting)
# ORCH-5709: a helper that is gone this long with tasks open is said; shorter is a start on its way (orch ends
# a session and starts it again, a wrapper takes one more turn)
GONE_SECONDS = 30


def _cache_path(root: Path) -> Path:
    return root / ".orch" / "run" / "pull-checks.json"


def _read(root: Path) -> dict:
    try:
        data = json.loads(_cache_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and isinstance(data.get("pulls", {}), dict) else {}


def _write(root: Path, data: dict) -> None:
    p = _cache_path(root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        procs.write_text_atomic(p, json.dumps(data))
    except OSError:
        pass


def open_pulls(ticket: dict) -> list[str]:
    """The ticket's GitHub pull request references not recorded as merged or closed."""
    out = []
    for r in ticket.get("refs") or []:
        url = r.get("url") if isinstance(r, dict) else None
        if ghmerge.is_pr_url(url) and (r.get("status") or "") not in GONE and url not in out:
            out.append(url)
    return out


def finish_hint(root: Path, ticket: dict) -> str | None:
    """The next step for a helper that sends a ticket to Review while its pull request is not recorded as
    merged or closed. A hint only: the move itself always works. With the merge queue on it never names
    `orch ref wait --merge` for the queue's base branches, where that is refused (ORCH-5737)."""
    pulls = open_pulls(ticket) if ticket.get("status") == "review" else []
    # the recorded state can be old: ask GitHub, and say nothing for a pull request it does not call open
    looks = {u: got for u in pulls if (got := ghmerge.checks(u) or {}).get("state") == "OPEN"}
    if not looks:
        return None
    key = ticket.get("key") or ticket["id"]
    queue = mergequeue.Queue(root)
    try:
        bases, waiting = queue.snapshot["bases"], queue.waiting
    except Refused:
        return None  # a queue is on but did not answer: no guess that could lead past it
    left = [u for u in looks if u.lower() not in waiting]
    if not left:
        return f"nothing is left to do on this ticket: {', '.join(looks)} is in the merge queue"
    for url in left:
        base = looks[url].get("base")
        if bases and (not base or base in bases):  # as `orch ref wait --merge` decides it
            ready = "mark it ready, then " if looks[url].get("draft") else ""
            return (
                f"the pull request is still open and not in the merge queue ({url}). If the ticket says to "
                f"merge it, {ready}put it in the queue: orch {' '.join(queue.add_args(url, key))}"
            )
    only = f" {left[0]}" if len(left) < len(looks) else ""  # the others are the queue's to merge
    return (
        f"the pull request is still open ({left[0]}). If the ticket says to merge it once its checks pass, "
        f"wait for them and merge it: orch ref wait {key}{only} --merge"
    )


def _helper(root: Path, ticket: dict) -> tuple[str, dict | None]:
    """(none | idle | busy, run record): busy = a helper works or waits on something; idle = at its prompt."""
    rec = runs.read(root, ticket["id"])
    if not runs.snapshot(root, rec=rec).alive:
        return "none", rec
    sig = runwatch.signal(rec, runwatch.waiting_on(root, rec, ticket))
    return ("idle" if sig == "idle" else "busy"), rec


def helper_busy(root: Path, ticket: dict) -> bool:
    """A helper works on the ticket or waits on something (not idle at its prompt, not gone)."""
    return _helper(root, ticket)[0] == "busy"


def _left_open(
    root: Path, tickets_: list[dict], queue: mergequeue.Queue | None = None
) -> list[tuple[dict, str, str]]:
    """(ticket, helper state, pull request) for every ticket in Review with an open pull request, no helper
    at work and none of its pull requests in the merge queue (ORCH-1741: the queue merges it or wakes the
    helper; the person has nothing to do meanwhile)."""
    queue = queue or mergequeue.Queue(root)
    out = []
    for t in tickets_:
        if t.get("status") != "review" or t.get("general") is True:
            continue
        pulls = [u for u in open_pulls(t) if u.lower() not in queue.waiting]
        if not pulls or _open_question(t):  # an open question is the ticket's one card (ORCH-1741)
            continue
        helper, _ = _helper(root, t)
        if helper != "busy":
            out += [(t, helper, url) for url in pulls]
    return out


def look(root: Path, tickets_: list[dict], now: float | None = None) -> int:
    """Ask GitHub about the pull requests whose last look is older than CHECK_EVERY and keep the answers.
    An open Merge card whose pull request moved on is replaced (mergecards.renew, ORCH-4722).
    Returns how many were read. Run detached (`orch needs --look-at-pulls`); never raises."""
    now = time.time() if now is None else now
    data = _read(root)
    pulls = data.get("pulls") or {}
    cards = mergecards.open_cards(tickets_)
    wanted = {url for _, _, url in _left_open(root, tickets_)} | {url for _, _, url in cards}
    # read longest ago first: with more than fit in CHECK_EVERY the last ones were never read (ORCH-6208)
    last = {u: float((pulls.get(u) or {}).get("at") or 0) for u in wanted}
    stale = [u for u in sorted(wanted, key=lambda u: (last[u], u)) if now - last[u] >= CHECK_EVERY]
    n = 0
    for url in stale[:MAX_PULLS]:
        old = pulls.get(url) or {}
        got = ghmerge.checks(url) or {"state": "UNKNOWN", "head": "", "green": False}  # asked again later
        same = old.get("green") and got["green"] and old.get("head") == got["head"]
        pulls[url] = {**got, "at": now, "green_since": old.get("green_since") if same else now}
        n += 1
        for tid, q, card_url in cards:
            if card_url == url:
                mergecards.renew(root, tid, q, url, got)
    data = _read(root)  # another look may have finished meanwhile: keep its answers
    data["pulls"] = {u: v for u, v in {**(data.get("pulls") or {}), **pulls}.items() if u in wanted}
    _write(root, data)
    return n


def _spawn_look(root: Path) -> None:
    """One detached `orch needs --look-at-pulls`, from a neutral folder (as the copies cleanup does)."""
    if os.environ.get("ORCH_NO_PULL_LOOK"):  # tests: never the real GitHub
        return
    env = {**os.environ, "ORCH_ROOT": str(root)}
    procs.background_start(  # False = not now (busy, budget used up): the next needs starts the look
        root,
        procs.orch_python_argv("needs", "--look-at-pulls"),
        cwd=Path(os.path.realpath(tempfile.gettempdir())),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt",
    )


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _ready(seen) -> bool:
    return isinstance(seen, dict) and seen.get("green") is True and seen.get("state") == "OPEN"


def _young(seen, now: float) -> bool:
    """Its checks passed less than UNMERGED_WAIT ago (the time is known): it still waits to be merged."""
    since = seen.get("green_since") if isinstance(seen, dict) else None
    known = isinstance(since, (int, float)) and not isinstance(since, bool)
    return known and 0 <= now - since < UNMERGED_WAIT


def merging_ids(
    root: Path, tickets_: list[dict], queue: mergequeue.Queue | None = None, now: float | None = None
) -> set[str]:
    """FX-04: the tickets whose open pull request passed its checks less than UNMERGED_WAIT ago, with no
    older one left open: they wait to be merged and need nobody yet. From the last look only."""
    now = time.time() if now is None else now
    pulls = _read(root).get("pulls") or {}
    young, old = set(), set()
    for t, _, url in _left_open(root, tickets_, queue):
        seen = pulls.get(url)
        if _ready(seen):
            (young if _young(seen, now) else old).add(t["id"])
    return young - old


def unmerged_ids(
    root: Path, tickets_: list[dict], queue: mergequeue.Queue | None = None, now: float | None = None
) -> set[str]:
    """ORCH-1741: the tickets that have the "passed its checks but was not merged" row, from the last look
    only (GitHub is not asked). Their Check card gives way to that row: one card per ticket. FX-04: not one
    whose checks only just passed (merging_ids)."""
    now = time.time() if now is None else now
    pulls = _read(root).get("pulls") or {}
    return {
        t["id"]
        for t, _, url in _left_open(root, tickets_, queue)
        if _ready(pulls.get(url)) and not _young(pulls.get(url), now)
    }


def _unmerged_rows(root: Path, tickets_: list[dict], now: float) -> list[dict]:
    left = _left_open(root, tickets_)
    cards = {url for _, _, url in mergecards.open_cards(tickets_)}  # looked at too, never a row (ORCH-4722)
    if not left and not cards:
        return []
    data = _read(root)
    pulls = data.get("pulls") or {}
    rows = []
    due = any(now - float((pulls.get(u) or {}).get("at") or 0) >= CHECK_EVERY for u in cards)
    for t, helper, url in left:
        seen = pulls.get(url) if isinstance(pulls.get(url), dict) else None
        if seen is None or now - float(seen.get("at") or 0) >= CHECK_EVERY:
            due = True
        if not _ready(seen) or _young(seen, now):
            continue  # FX-04: checks that only just passed still wait to be merged: no row yet
        tid = t["id"]
        if any(r["ticket"] == tid for r in rows):
            continue  # one row per ticket: its first pull request that is ready
        key = t.get("key") or tid
        rows.append(
            {
                "id": f"core:unmerged:{tid}",
                "source": "core",
                "kind": "helper:unmerged",
                "ticket": tid,
                "title": " ".join(str(t.get("title") or tid).split())[:200] or tid,
                "text": UNMERGED,
                "tone": "needs-you",
                "since": _iso(float(seen.get("green_since") or seen.get("at") or now)),
                "cli": f"orch run start {key}",
                # W-040: when GitHub was last asked (the card says how fresh its "checks passed" is)
                "pull": {"url": url, "head": seen["head"], "checked_at": _iso(float(seen.get("at") or now))},
                "helper": helper,
            }
        )
    if due and shutil.which("gh") and now - float(data.get("asked_at") or 0) >= ASK_EVERY:
        _write(root, {**data, "asked_at": now})
        try:
            _spawn_look(root)
        except OSError:
            pass
    return rows


def _idle_rows(root: Path, tickets_: list[dict], now: float) -> list[dict]:
    rows = []
    for t in tickets_:
        if t.get("status") in (*FINISHED, "waiting") or t.get("general") is True:
            continue
        if any(q.get("answer") is None for q in t.get("questions") or []):
            continue  # it asked a person: that question is the row
        if addons.scheduled_by_addon(t):
            continue  # ORCH-4349: a role between its runs waits for its next start, it is not stuck
        helper, rec = _helper(root, t)
        since = runwatch.idle_since(rec) if helper == "idle" else None
        secs = runwatch._age(since, now)
        if secs is None or secs < IDLE_MINUTES * 60:
            continue
        tid = t["id"]
        rows.append(
            {
                "id": f"core:idle:{tid}",
                "source": "core",
                "kind": "helper:idle",
                "ticket": tid,
                "title": " ".join(str(t.get("title") or tid).split())[:200] or tid,
                "text": f"The helper has been idle for {runwatch.span(secs)} with nothing running.",
                "tone": "warn",
                "since": since,
                "cli": f'orch run send {t.get("key") or tid} "Carry on with the open tasks."',
            }
        )
    return rows


def open_tasks(t: dict) -> int:
    """How many of the ticket's tasks are neither done nor "won't do"."""
    return sum(
        1
        for c in t.get("checklist") or []
        if isinstance(c, dict) and not c.get("done") and not c.get("wont_do")
    )


def gone(root: Path, t: dict, now: float, limited=None, cut: bool = False) -> str | None:
    """ORCH-5709: since when this ticket's helper is gone with work left, else None. A ticket a helper
    started (`started`: a person moving it back by hand takes that off), in To do or still marked Working,
    with a task open, no open question and no wait, and nothing that works on it or is about to: no helper
    (a record of one that was killed counts as none), no session of its own, no place in the line, no
    schedule of an add-on, no usage-limit stop that starts it again (limited: those tickets, read once by
    the caller), and not stopped by a person (their Stop is their choice).
    cut: a restart of the computer cut its run (restartcut.find): also with no task open (none written yet, or
    only the end was missing) and on an add-on's schedule, where the cut run would else be lost."""
    from orch import holders, limitstop, runs_live, tickets

    if t.get("started") is not True or t.get("status") not in ("ready", "active"):
        return None
    if t.get("general") is True or tickets.is_hidden(t) or not (cut or open_tasks(t)):
        return None
    if t.get("waiting_on") or _open_question(t) or (not cut and addons.scheduled_by_addon(t)):
        return None
    tid = t["id"]
    rec = runs.read(root, tid)
    if runs.snapshot(root, rec=rec).held:
        return None
    if t["status"] == "active" and not rec and not cut:
        return None  # no helper ever held it or a start is on its way: `orch run status` settles that
    since = t.get("updated_at")
    try:
        if now - runs._parse(since) < GONE_SECONDS:
            return None
    except (TypeError, ValueError):
        return None
    if tid in (limited if limited is not None else limitstop.read(root).get("tickets") or {}):
        return None
    if any(i.get("via") == "slots" and not i.get("delivered_at") for i in runs._pending_read(root, tid)):
        return None
    if runs_live.person_stopped(root, tid) or holders.working(root, tid, now):
        return None
    return since


def _gone_rows(root: Path, tickets_: list[dict], now: float) -> list[dict]:
    from orch import limitstop, tend, tickets

    rows, limited, state = [], None, None
    for t in tickets_:
        if t.get("started") is not True or t.get("status") not in ("ready", "active"):
            continue  # nothing is read for every other ticket
        if limited is None:
            limited = limitstop.read(root).get("tickets") or {}
        since = gone(root, t, now, limited)
        if since is None:
            continue
        if now - runs._parse(since) < tend.ROW_WAIT:
            if state is None:
                state = tend.read_state(root)
            if tend.continues(root, t, state, now):
                continue  # where the helper watcher runs it continues it by itself first: no row before that
        tid, left = t["id"], open_tasks(t)
        rows.append(
            {
                "id": f"core:gone:{tid}",
                "source": "core",
                "kind": "helper:gone",
                "ticket": tid,
                "title": _title(t),
                "text": f"{tickets.STOPPED_TEXT} {left} task{'' if left == 1 else 's'} open.",
                "tone": "needs-you",
                "since": since,
                "cli": f"orch run start {t.get('key') or tid}",
            }
        )
    return rows


def _title(t: dict) -> str:
    return " ".join(str(t.get("title") or t["id"]).split())[:200] or t["id"]


def _clip(text: str, n: int = 500) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _open_question(t: dict) -> bool:
    return any(q.get("answer") is None for q in t.get("questions") or [] if isinstance(q, dict))


def _permission_rows(root: Path, tickets_: list[dict], now: float) -> list[dict]:
    """A live helper that has waited on a person's OK on its screen (a permission prompt) too long."""
    rows = []
    for t in tickets_:
        if t.get("status") in FINISHED or t.get("general") is True:
            continue
        rec = runs.read(root, t["id"])
        live = (rec or {}).get("live") or {}
        if not rec or rec.get("mode") != "live" or live.get("state") != "attention":
            continue
        if not runs.snapshot(root, rec=rec).alive:
            continue
        secs = runwatch._age(live.get("since"), now)
        if secs is None or secs < PERMISSION_MINUTES * 60:
            continue
        key = t.get("key") or t["id"]
        rows.append(
            {
                "id": f"core:permission:{t['id']}",
                "source": "core",
                "kind": "helper:permission",
                "ticket": t["id"],
                "title": _title(t),
                "text": f"{_start_screen(rec)}The helper has waited {runwatch.span(secs)} for your OK on its "
                "screen.",
                "tone": "needs-you",
                "since": live["since"],
                "cli": f"orch run screen {key}",
            }
        )
    return rows


def _start_screen(rec: dict) -> str:
    """ORCH-5695: what the helper's tool asks on a start screen orch knows (runs_live.check_starting keeps
    the words on the run: "<tool> asks whether to trust this folder. Open the live session ..."): its first
    sentence, so the row says what the OK is for. "" once the tool has been up, or when nothing is known."""
    why = (rec.get("live") or {}).get("why")
    if rec.get("up") or not isinstance(why, str) or ". " not in why:
        return ""
    return _clip(why.split(". ", 1)[0], 200) + ". "


def _check_runs(item: dict) -> list[dict]:
    """The step's recorded check runs (command evidence with an exit code), oldest first."""
    return [
        e
        for e in item.get("evidence") or []
        if isinstance(e, dict) and e.get("type") == "command" and "exit" in e
    ]


def failed_runs(item: dict) -> int:
    """How many of the step's last recorded check runs failed in a row (non-zero exit)."""
    n = 0
    for e in reversed(_check_runs(item)):
        if e.get("exit") in (0, None):
            break
        n += 1
    return n


def _failing_rows(root: Path, tickets_: list[dict], now: float) -> list[dict]:
    """An open step whose last FAILED_RUNS recorded checks all failed: the helper keeps failing at it."""
    rows = []
    for t in tickets_:
        if t.get("status") in FINISHED or t.get("general") is True:
            continue
        for item in t.get("checklist") or []:
            if not isinstance(item, dict) or item.get("done") or item.get("wont_do"):
                continue
            n = failed_runs(item)
            if n < FAILED_RUNS:
                continue
            last = _check_runs(item)[-1]
            step = " ".join(str(item.get("text") or "").split())[:120]
            since = last.get("ran_at") or last.get("at") or _iso(now)
            rows.append(
                {
                    "id": f"core:failing:{t['id']}",
                    "source": "core",
                    "kind": "helper:failing",
                    "ticket": t["id"],
                    "title": _title(t),
                    "text": _clip(f'The check failed {n} times in a row on the step "{step}".'),
                    "tone": "bad",
                    "since": since,
                    "cli": f"orch ticket show {t.get('key') or t['id']}",
                }
            )
            break  # one row per ticket: its first failing step
    return rows


def _unsure_rows(root: Path, tickets_: list[dict], now: float) -> list[dict]:
    """A ticket in Review the Reviewer left for the person (reviewer.json `left`): it waits for their check.
    A ticket whose own question waits has that question as its row."""
    from orch import reviewer, tickets

    state = reviewer._read_state(root)
    rows = []
    for t in tickets_:
        mine = state.get(t["id"]) or {}
        why = mine.get("left")
        if t.get("status") != "review" or not isinstance(why, str) or not why or _open_question(t):
            continue
        said = " ".join(why.split()).rstrip(".")
        ask = (
            "Wait for the merge: the ticket then closes or comes back by itself."
            if tickets.unmerged_pulls(t)
            else reviewer.ask_left(why)
        )
        rows.append(
            {
                "id": f"core:unsure:{t['id']}",
                "source": "core",
                "kind": "reviewer:unsure",
                "ticket": t["id"],
                "title": _title(t),
                # ORCH-3457: why it waits for the person and what they are asked to do, never "not sure"
                "text": _clip(f"{said[:1].upper()}{said[1:]}. {ask}"),
                # ORCH-1717: Home shows this plain reason with a Check mark (phone and orch needs keep text)
                "short": reviewer.plain_left(why),
                "tone": "needs-you",
                "since": t.get("updated_at") or _iso(now),
                "cli": f"orch ticket show {t.get('key') or t['id']}",
            }
        )
    return rows


def _not_parked(root: Path, tickets_: list[dict]) -> list[dict]:
    """ORCH-5657: the ticket a wait is on is found in the ticket index, not only in this list (the callers
    pass the tickets that can be stuck, never a finished one)."""
    from orch import parked

    try:
        return parked.without(tickets_, root=root)
    except Exception:  # noqa: BLE001 - what waits for a person must always be listed
        return tickets_


def _one_per_ticket(rows_: list[dict], tickets_: list[dict]) -> list[dict]:
    """ORCH-2431: one row per ticket at most. A ticket whose own question waits has that question as its
    row; of several rows of work that stopped the first stays (a helper waiting for an OK, a failing step,
    the Reviewer not sure, a pull request left open, an idle helper, a helper that is gone)."""
    asked = {t.get("id") for t in tickets_ if isinstance(t, dict) and _open_question(t)}
    out, seen = [], set(asked)
    for r in rows_:
        if r["ticket"] not in seen:
            seen.add(r["ticket"])
            out.append(r)
    return out


def stuck_rows(root: Path, tickets_: list[dict], now: float | None = None) -> list[dict]:
    """Only the stuck tickets (STUCK_KINDS), for the phone. Never raises. A parked ticket (parked.py) gives
    no row (ORCH-2431)."""
    now = time.time() if now is None else now
    tickets_ = _not_parked(root, tickets_)
    out: list[dict] = []
    for make in (_permission_rows, _failing_rows, _unsure_rows):
        try:
            out += make(root, tickets_, now)
        except Exception:  # noqa: BLE001, S112 - what waits for a person must always be listed
            continue
    return _one_per_ticket(out, tickets_)


@ticketindex.reuse()  # one look at the ticket files, not one per live helper
def rows(root: Path, tickets_: list[dict], now: float | None = None) -> list[dict]:
    """The rows for `orch needs`. A broken run record or cache never breaks the list."""
    now = time.time() if now is None else now
    tickets_ = _not_parked(root, tickets_)
    out: list[dict] = stuck_rows(root, tickets_, now)
    for make in (_unmerged_rows, _idle_rows, _gone_rows):
        try:
            out += make(root, tickets_, now)
        except Exception:  # noqa: BLE001, S112 - what waits for a person must always be listed
            continue
    return _one_per_ticket(out, tickets_)
