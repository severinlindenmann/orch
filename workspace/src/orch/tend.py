"""One pass of the helper watcher (`orch run tend`, ORCH-78): what a person watching the helpers did by hand.

- Sessions stay open while their ticket is worked on, so the tool's prompt cache stays warm (ORCH-149). A
  live session at its prompt on a ticket that is in Review, Done or Dropped is ended after
  END_FINISHED_MINUTES (ORCH-4721), and the next start is fresh from the ticket. One on a
  ticket that only waits (on a person's answer, a time or another ticket) is ended early only
  when the sessions are full (runs_live._crowded); otherwise it stays open until the idle limit
  (workspace.live_idle_minutes, an hour). Its conversation stays on the ticket, so the answer, the time or
  a person's Continue resumes it, and the slot is free for the next ticket meanwhile. A ticket waiting on
  another ticket is started again here once that one is finished (nothing else promises that wake-up).
  Waiting on something outside (a release, a CI run) is no reason to end either. A ticket that is Waiting
  (`orch wait`, any kind) is a quiet state (R2.6): its helper is never reminded or started fresh here.
- A live session idle at its prompt with nothing running for IDLE_MINUTES, on a ticket still being worked on,
  gets one message with what changed since it went quiet (ticket history, its pull request's last look, the
  open steps).
- A helper that stopped right after its start (its first turn ended within EARLY_TURN_SECONDS, ORCH-190: it
  asked "shall I go ahead?" in its own window, where nobody reads it, and the tool showed a greyed-out "go
  ahead" in the box) gets that message after EARLY_IDLE_MINUTES instead, and is started fresh when it still
  has not moved EARLY_RESTART_MINUTES after it: no person needed, no wait for the idle limit.
- ORCH-318: a helper idle at its prompt with open steps (and no question, no wait, no running command) is sent
  on after OPEN_STEPS_SECONDS, whenever it stopped. The second time on one ticket, the ticket also moves up to
  Opus (a person's own model choice stays). This replaces the IDLE_MINUTES reminder for that case.
- When it is still idle near the idle limit (BEFORE_LIMIT ahead of it; the cache is gone by then) and nothing
  happened on the ticket since that message, its session is ended and the helper is started fresh from the
  ticket (at most once per RESTART_EVERY per ticket; after that the idle row in `orch needs` is for a person).
- Tickets waiting in line for a free slot start in priority order (runs_live.start_waiting).
- ORCH-179: a helper that stopped on the subscription's usage limit (the last answer in its saved conversation
  is the limit error, or its run ended on it) is noted with the reset time (limitstop). Until then nobody is
  reminded, started fresh or woken, and automatic starts wait in line; after it, each noted ticket that is
  still worked on starts again on its earlier conversation (a live session still at the limit is ended first).
  ORCH-642: the tool's own notice counts too ("Usage limit reached · continuing automatically at 7:10pm"),
  also when the session still shows as working (the tool ends such a turn without the Stop hook) for
  STUCK_WORKING_SECONDS. When the login changed meanwhile (Usage switched the account: "Automatic continue
  stopped · your login changed"), nothing continues it by itself: it gets one message to carry on at once
  (at most once per CARRY_AGAIN_SECONDS), and the hold is lifted for every other ticket too.

- ORCH-4650: a live session stopped on the tool's own question that it belongs to another account (Usage
  switched the subscription) is answered: it goes on with the account in use now.

- ORCH-4860: the record of a helper that was killed (a restart, kill -9) is taken away a day after it was
  last seen; until then `orch run list` shows it as ended.

- ORCH-4845: a password or key kept for a Chat card whose time is over leaves the key store (chatkeys.settle),
  also while automation is paused.

- ORCH-5709: a started ticket whose helper is gone with tasks open, that asks and waits for nothing
  (stuck.gone: the helper ended by itself, ended with an error or was killed), is continued once by itself,
  in the full pass and in the background pass (wakes). It is continued again only after the helper finished
  a task since; else its row in `orch needs` is for a person. Never a ticket orch may not start by itself
  (dispatcher.why_not), one a person stopped, or one that stopped more than CONTINUE_WITHIN ago.

- ORCH-6868: a run that a restart of the computer cut (restartcut) goes on by itself, whatever was continued
  before, also on a repeat and on a ticket with no tasks yet. The helper is told to look at what it already
  did before it repeats anything outside. Cut again within CONTINUE_WITHIN with no task finished: a person's.

Every action is a line in the ticket's history. Nothing else happens while automation is paused
(`orch pause`). The pass runs by itself while the dispatcher is on (ownpasses), or from a repeating script.
A session with input still waiting to go in, a
running command (a CI watcher, a test run), helpers of its own still running in the background, a question on
its screen, or a person who typed to it in its window in the last bgwork.TALK_MINUTES is never touched
(ORCH-267).
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

from orch import (
    adapters,
    addons,
    bgwork,
    brake,
    chatkeys,
    dispatcher,
    history,
    holders,
    limitstop,
    mergequeue,
    procs,
    restartcut,
    runs,
    runs_live,
    runs_switch,
    runtoken,
    runwatch,
    startwhen,
    stopstep,
    stuck,
    tickets,
    worklimits,
)

BY = "agent:helper-watcher"
VIA = "watcher"
IDLE_MINUTES = 20  # idle with nothing running, ticket still Working: one message
EARLY_TURN_SECONDS = 5 * 60  # the first turn ended this soon after the start: it stopped instead of working
EARLY_IDLE_MINUTES = 3  # such a helper gets the message this soon
OPEN_STEPS_SECONDS = 45  # ORCH-318: idle with open steps, no question, no wait: sent on this soon
EARLY_RESTART_MINUTES = 5  # ... and is started fresh when nothing changed this long after it
RESTART_MINUTES = 10  # at least this long after the message (and idle the full limit), nothing changed: fresh
END_WAITING_MINUTES = 5  # quiet this long, waiting on a time or ticket (not a person), sessions full
END_FINISHED_MINUTES = 10  # quiet this long on a Review/Done/Dropped ticket
BEFORE_LIMIT = 5 * 60  # a stuck helper starts fresh this long before any `orch run` call closes it silently
RESTART_EVERY = 6 * 3600  # at most one fresh start per ticket in this time
FINISHED = runs_live.FINISHED
# something wakes these ("tickets": an epic's sub-tickets, ORCH-4302); "external" is only left alone
WAIT_KINDS = ("person", "time", "ticket", "pr", "tickets")
STATE_MAX = 256 * 1024
# ORCH-642: "working" this long with no hook: look whether it stopped on the limit
STUCK_WORKING_SECONDS = 2 * 60
CARRY_AGAIN_SECONDS = 10 * 60  # a carry-on that did not take is sent again after this
# ORCH-4101: a git or gh step (push, fetch, pr create) running this long with the helper idle at its prompt
# has likely hung: noted on the ticket once, and no longer a reason to keep the slot ...
GIT_FLAG_MINUTES = 10
GIT_STOP_MINUTES = 30  # ... and stopped (its shell and everything under it) after this
# ORCH-4139: the agent tool's own git file watcher (`git fsmonitor--daemon run`) under a helper is ended after
# this long, working or idle; the agent tool starts a fresh one when it needs it.
WATCHER_STOP_MINUTES = 10
# ORCH-4651: any other git the agent tool started for itself (status, fetch) has hung after this long; it is
# stopped under every helper, busy or idle, live or one-step.
TOOL_GIT_STOP_MINUTES = 20
# ORCH-4787: others wait in line for a free place: a finished ticket's session quiet this long makes room
ROOM_SECONDS = 2 * 60
# ORCH-5709: a helper that is gone with tasks open is continued by itself only this long after it stopped
# (older work is a person's to pick up again: its row in `orch needs`) ...
CONTINUE_WITHIN = 24 * 3600
# ... and its row waits this long for that automatic Continue (the background pass looks once a minute)
ROW_WAIT = 90


def _state_path(root: Path) -> Path:
    return runs.run_dir(root) / "tend.json"


def _read_state(root: Path) -> dict:
    try:
        p = _state_path(root)
        if p.stat().st_size > STATE_MAX:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _write_state(root: Path, state: dict) -> None:
    with contextlib.suppress(OSError):
        runs.run_dir(root).mkdir(parents=True, exist_ok=True)
        runs._atomic(_state_path(root), json.dumps(state, indent=1) + "\n")


def _ts(iso: str | None) -> float | None:
    try:
        return runs._parse(iso) if iso else None
    except (TypeError, ValueError):
        return None


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _clock(iso: str | None) -> str:
    t = _ts(iso)
    return time.strftime("%H:%M", time.localtime(t)) if t is not None else "?"


def _key(t: dict) -> str:
    return str(t.get("key") or t.get("id"))


def _what_changed(root: Path, t: dict, since: str | None) -> str:
    """The facts for the reminder: history since the helper went quiet, its pull requests, the open steps."""
    s = _ts(since) or 0
    lines = [
        f"- {_clock(h.get('at'))} {h.get('by')}: {' '.join(str(h.get('text') or '').split())[:160]}"
        for h in history.lines(root, t)
        if (_ts(h.get("at")) or 0) > s and h.get("by") != BY
    ][-5:]
    out = ["What changed on the ticket since you went quiet:"]
    out += lines or ["- nothing"]
    pulls = (stuck._read(root).get("pulls") or {}) if stuck.open_pulls(t) else {}
    for url in stuck.open_pulls(t)[:3]:
        seen = pulls.get(url)
        if not isinstance(seen, dict):
            out.append(f"Pull request {url}: not looked at yet.")
            continue
        state = str(seen.get("state") or "").lower()
        if state in ("merged", "closed"):
            word = state
        elif seen.get("green") is True:
            word = "every check passed, not merged"
        elif seen.get("draft") is True:
            word = "a draft, its checks run once it is marked ready"  # a draft's own red check is on purpose
        elif seen.get("green") is False and seen.get("failed"):
            word = "a check failed or was cancelled"
        else:
            word = "checks not finished"
        at = _clock(_iso(seen["at"])) if isinstance(seen.get("at"), (int, float)) else "?"
        out.append(f"Pull request {url}: {word} (looked at {at}).")
    open_steps = [c for c in t.get("checklist") or [] if not c.get("done") and not c.get("wont_do")]
    if open_steps:
        out.append("Open tasks: " + "; ".join(f"{c['id']} {str(c.get('text'))[:80]}" for c in open_steps[:3]))
    return "\n".join(out)


EARLY_WORDS = (
    "You stopped right after the start. Nobody reads this window: do not wait here for a go-ahead. "
    "Ask a person only with orch ask, otherwise carry on.\n"
)


def nudge_text(root: Path, t: dict, idle_secs: int | None, since: str | None, early: bool = False) -> str:
    k = _key(t)
    return (
        f"The helper watcher: you have been idle at your prompt for {runwatch.span(idle_secs)} with nothing "
        f"running, and {k} is still being worked on.\n"
        + (EARLY_WORDS if early else "")
        + _what_changed(root, t, since)
        + f"\nCarry on with the next open task. If you wait on something, say so (orch wait or orch ask); if "
        f"you are finished, run orch ticket status {k} done. If nothing happens until it has been idle "
        f"for {runwatch.span(EARLY_RESTART_MINUTES * 60 if early else int(runs_live.idle_seconds(root)))}"
        + (" more" if early else "")
        + ", this session is ended and a fresh one starts from the ticket."
    )


def _move_up(root: Path, tid: str, n: int) -> str:
    """The second early stop on one ticket: the small model is not carrying it, move it up to Opus."""
    try:
        t, moved = tickets.move_up(root, tid, f"the helper stopped with open tasks {n} times", BY)
    except Exception:  # noqa: BLE001 - a person's model choice (or a broken ticket) stays as it is
        return ""
    if not moved:
        return ""
    with contextlib.suppress(Exception):
        runs_switch.switch_model(root, tid, "opus", BY)
    return " The ticket moved up to Opus."


def restart_text(t: dict) -> str:
    return (
        f"The helper watcher started you fresh: the earlier session sat idle at its prompt and did not move "
        f"after a reminder. Read the ticket (orch ticket show {_key(t)}) and go on from the first open task."
    )


def _early(rec: dict, since: str | None) -> bool:
    """The run went idle within EARLY_TURN_SECONDS of its start: its first turn ended before any real work."""
    start, idle = _ts(rec.get("started_at")), _ts(since)
    return start is not None and idle is not None and 0 <= idle - start <= EARLY_TURN_SECONDS


def _finished(t: dict) -> int:
    tasks = [c for c in t.get("checklist") or [] if isinstance(c, dict)]
    return sum(1 for c in tasks if c.get("done") or c.get("wont_do"))


def restart_cut(root: Path, t: dict, state: dict, now: float) -> dict | None:
    """ORCH-6868: the run a restart of the computer cut on this ticket (restartcut.find) when it still has its
    own automatic Continue, else None. Each cut run has one. The next one within CONTINUE_WITHIN has none
    unless a task was finished since, so work that brings the computer down is not started again and again."""
    try:
        cut = restartcut.find(root, t["id"], now)
    except Exception:  # noqa: BLE001 - not known: the ticket follows the usual rules
        return None
    if cut and cut["idle"] and not _open_steps(t):
        return None  # its session only stood open after the work: nothing was cut
    if cut and addons.scheduled_by_addon(t, off=True):
        return None  # a person switched the repeat off meanwhile
    seen = state.get(f"cut:{t['id']}") if cut else None
    if isinstance(seen, dict):
        if seen.get("run") == cut["run"]:
            return None
        at, done = _ts(seen.get("at")), seen.get("done")
        if at is not None and now - at < CONTINUE_WITHIN and _finished(t) <= (done or 0):
            return None
    return cut


def continues(root: Path, t: dict, state: dict, now: float) -> bool:
    """ORCH-5709: orch may continue this ticket (stuck.gone says its helper is gone with tasks open) by
    itself now: it stopped less than CONTINUE_WITHIN ago, automation is not paused, orch may start it by
    itself (dispatcher.why_not: no person holds it, it was put where it is on this computer) and it was
    not continued already with no task finished since (state: tend.json). A ticket still marked Working
    (its helper was killed) is first made To do by the pass, so it counts as one that will be."""
    if restart_cut(root, t, state, now):
        if brake.paused(root) is not None:
            return False
        return t.get("status") == "active" or dispatcher.why_not(root, t, set(), cut=True) is None
    if state.get(f"cut:{t['id']}") and restartcut.find(root, t["id"], now):
        return False  # cut again, or that Continue did not work: a person's, not one more by the rule below
    seen = state.get(f"gone:{t['id']}")
    if isinstance(seen, dict):
        done = seen.get("done")
        if not isinstance(done, int) or _finished(t) <= done:
            return False
    stopped = _ts(t.get("updated_at"))
    if stopped is None or now - stopped > CONTINUE_WITHIN or brake.paused(root) is not None:
        return False
    return t.get("status") == "active" or dispatcher.why_not(root, t, set()) is None


def read_state(root: Path) -> dict:
    """What the watcher remembers (tend.json), for a reader that asks `continues`."""
    return _read_state(root)


def _gones(root: Path, now: float, state: dict) -> list[dict]:
    """ORCH-5709: the started tickets whose helper is gone with tasks open (stuck.gone): one still marked
    Working (its helper was killed) is made To do ("settle"), one in To do that orch may continue by itself
    is continued ("continue"). Only tickets in To do or Working are read."""
    from orch import ticketindex

    out = []
    limited = limitstop.read(root).get("tickets") or {}
    for r in ticketindex.rows(root):
        if r.get("status") not in ("ready", "active") or r.get("hidden") or not r.get("started"):
            continue  # only a ticket a helper started on has its file read, once a minute
        try:
            t = tickets.load(root, r["id"])
        except Exception:  # noqa: BLE001, S112 - a broken ticket is never acted on
            continue
        cut = restart_cut(root, t, state, now) is not None
        if stuck.gone(root, t, now, limited, cut) is None:
            continue
        row = {"ticket": t["id"], "key": _key(t), "t": t}
        if t["status"] == "active":
            out.append({**row, "action": "settle"})
        elif continues(root, t, state, now):
            out.append({**row, "action": "continue"})
    return out


def _continue(root: Path, row: dict, state: dict, now: float) -> str:
    """Act on one row of _gones; returns the history line ("" when the move wrote its own)."""
    tid = row["ticket"]
    if row["action"] == "settle":
        runs.settle(root, tid, BY, ignore_input=True)
        return ""
    try:  # read again: a person may have stopped, started or moved it since the pass listed it
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001
        return ""
    cut = restart_cut(root, t, state, now)
    if stuck.gone(root, t, now, cut=cut is not None) is None or not continues(root, t, state, now):
        return ""
    mark = {"done": _finished(t), "at": _iso(now)}
    kw: dict = {}
    if cut:
        state[f"cut:{tid}"] = {**mark, "run": cut["run"]}
        if cut["mode"] == "oneshot":  # a repeat's run goes one step at a time and ends by itself: as before
            kw["mode"] = "oneshot"
    else:
        state[f"gone:{tid}"] = mark
    _write_state(root, state)  # before the start: a pass that dies here never starts it a second time
    try:
        r = runs.start(root, tid, runs_live.AUTOMATION_BY, **kw)
        how = f"run {r['run']}"
    except runs.Busy:
        how = "it waits in line for a free slot"
    except Exception as e:  # noqa: BLE001 - the reason goes into the history; its row is for a person now
        if cut:
            return f"The computer restarted and cut the helper; orch could not start it again by itself: {e}"
        return f"The helper stopped with tasks open and orch could not continue it by itself: {e}"
    if cut:
        return f"Started again after the computer restarted ({how})."
    return f"Continued it once by itself: the helper had stopped with tasks open ({how})."


def _forget_gones(root: Path, state: dict) -> None:
    """A ticket that is finished or gone needs no memory of its automatic Continue."""
    for k in [k for k in state if k.startswith(("gone:", "cut:"))]:
        if runs_live._status(root, k.partition(":")[2]) in (None, *FINISHED):
            state.pop(k)


def _open_steps(t: dict) -> bool:
    return any(not c.get("done") and not c.get("wont_do") for c in t.get("checklist") or [])


def _queued_pr(queue: mergequeue.Queue, waits: list[dict]) -> bool:
    """The helper waits on a pull request in the merge queue: the queue writes its verdict on the ticket and
    wakes the helper, so it is left alone (no reminder, no fresh start) until the queue is done with it."""
    refs = [w.get("ref") for w in waits if w.get("kind") in ("external", "pr") and w.get("ref")]
    return any(str(url).lower() in queue.waiting for url in refs)


def _waits(info: dict) -> list[dict]:
    return info.get("waiting_on") or []


def _hung(w: dict) -> bool:
    """A git or gh step (never a `--watch`) that has run GIT_FLAG_MINUTES or more."""
    return bool(w.get("hang_prone")) and _step_age(w) >= GIT_FLAG_MINUTES * 60


def _step_age(w: dict) -> int:
    """How long the git program itself has run, not the shell around it (`uv run pytest && git push`)."""
    age = w.get("step_seconds")
    return age if isinstance(age, int) else 0


def _stop_hung(row: dict) -> list[str]:
    """End each hung step's shell with everything under it. The pid is looked up again first: it must still
    be a shell the same agent started (never a number that went to another process meanwhile)."""
    agent = (row.get("rec") or {}).get("agent_pid")
    now_cmds = {c["pid"]: c for c in runwatch.tool_commands(agent, runwatch._ps_rows())}
    stopped = []
    for w in row["hung"]:
        c = now_cmds.get(w.get("pid"))
        if not c or not c.get("hang_prone") or _step_age(c) < max(_step_age(w), GIT_STOP_MINUTES * 60):
            continue  # ended, or another step (younger) under that shell now: never stopped
        if runs.kill_tree(c["pid"]):
            stopped.append(f"{c['label']} ({runwatch.span(_step_age(c))})")
    return stopped


def _old_watchers(rec: dict, table: list) -> list[dict]:
    limit = WATCHER_STOP_MINUTES * 60
    return [
        w for w in runwatch.session_watchers(rec.get("agent_pid"), table) if (w.get("seconds") or 0) >= limit
    ]


def _old_tool_git(rec: dict, table: list) -> list[dict]:
    limit = TOOL_GIT_STOP_MINUTES * 60
    return [g for g in runwatch.tool_git(rec.get("agent_pid"), table) if (g.get("seconds") or 0) >= limit]


def _stop_watchers(row: dict) -> list[str]:
    """End each old watcher's git program; its wrapper then ends by itself (`wait $watcher; ...`)."""
    return _stop_seen(row["watchers"], _old_watchers(row.get("rec") or {}, runwatch._ps_rows()))


def _stop_seen(seen: list[dict], again: list[dict]) -> list[str]:
    """End the git programs in `seen`; how long each ran. `again` is a fresh look at the same helper: the pid
    must still be such a git under the same agent and wrapper, at least as old as seen (never a number that
    went to another process meanwhile)."""
    now = {w["pid"]: w for w in again}
    stopped = []
    for w in seen:
        c = now.get(w["pid"])
        if not c or c["wrapper"] != w["wrapper"] or (c["seconds"] or 0) < (w["seconds"] or 0):
            continue
        if runs.kill_tree(c["pid"]):
            stopped.append(runwatch.span(c["seconds"]))
    return stopped


def transcript_of(root: Path, rec: dict) -> Path | None:
    """The saved conversation of a live session, or None when it is not known."""
    sid = rec.get("session")
    if not rec.get("agent"):
        return None
    if not isinstance(sid, str):  # ORCH-642: a live run record holds no session id; the ticket keeps it
        try:
            sid = tickets.sessions_for(
                root, rec["ticket"], tickets.load(root, rec["ticket"]), rec["agent"], runs.host()
            )
        except Exception:  # noqa: BLE001 - a broken ticket: no limit seen
            sid = None
        if not isinstance(sid, str):
            return None
    try:
        return adapters.transcript_path(
            rec["agent"], sid, root, folder=runs.workdir_for(root, rec, rec["ticket"])
        )
    except Exception:  # noqa: BLE001 - an unknown tool or copy
        return None


def limit_of(root: Path, rec: dict) -> dict | None:
    """The usage-limit stop a live session shows (the last answer in its saved conversation), or None."""
    path = transcript_of(root, rec)
    return None if path is None else limitstop.from_transcript(path)


def plan(root: Path, now: float | None = None, only: str | None = None, room: bool = False) -> list[dict]:
    """What a pass would do now, one row per live session that needs an action (read-only). only: look at
    that one ticket's session and nothing else (no resumes, no wakes: the live wrapper's own look). room:
    others wait in line, so a finished ticket's session ends after ROOM_SECONDS (make_room)."""
    now = time.time() if now is None else now
    state = _read_state(root)
    table = runwatch._table()
    queue = mergequeue.Queue(root)
    limit = runs_live.idle_seconds(root)  # the idle limit: the cache is gone after it
    crowded = runs_live._crowded(root)
    noted = limitstop.read(root).get("tickets") or {}
    held_all = limitstop.active(root, now) is not None  # no automatic start has anywhere to go
    from orch import managerparts

    # tasks of the Manager while it is on: done here only on Alone
    git_held, account_held = managerparts.holds(root, "git"), managerparts.holds(root, "account")
    out = []
    for rec in runs_live.records(root):
        if not runs.snapshot(root, rec=rec).alive or (only is not None and rec["ticket"] != only):
            continue
        tid = rec["ticket"]
        rec = runtoken.with_processes(root, tid, rec)  # what gets stopped below hangs off these numbers
        live_now = rec.get("mode") == "live" and not rec.get("closing")
        watchers = _old_watchers(rec, table) if live_now else []
        ending = {w["pid"] for w in watchers}
        hung_git = [g for g in _old_tool_git(rec, table) if g["pid"] not in ending]
        if (
            hung_git and not git_held
        ):  # ORCH-4651: under any helper, also a one-step run; never a reason for anything else
            key = runs_live.ref(root, tid)
            row = {"ticket": tid, "key": key, "run": rec["run"], "rec": rec, "tool_git": hung_git}
            out.append({**row, "action": "stop_tool_git"})
        if not live_now:
            continue
        if watchers:  # ORCH-4139: under any helper, working or idle; never a reason for anything else
            key = runs_live.ref(root, tid)
            out.append(
                {
                    "ticket": tid,
                    "key": key,
                    "run": rec["run"],
                    "rec": rec,
                    "action": "stop_watcher",
                    "watchers": watchers,
                }
            )
        if only is None and runs_live.account_question(root, rec) is not None:  # the wrapper looks itself
            key = runs_live.ref(root, tid)
            if not account_held:
                out.append({"ticket": tid, "key": key, "run": rec["run"], "action": "account", "rec": rec})
            continue
        live = rec.get("live") or {}
        since = _ts(live.get("since"))
        stuck_working = (
            live.get("state") == "working" and since is not None and now - since >= STUCK_WORKING_SECONDS
        )
        if live.get("state") in ("idle", "attention") or stuck_working:
            hit = limit_of(root, rec)
            if hit is not None and hit.get("switched"):
                # the account changed while it waited at the limit: carry it on now
                seen = state.get(f"carry:{tid}") or {}
                if seen.get("run") != rec["run"] or now - (_ts(seen.get("at")) or 0) >= CARRY_AGAIN_SECONDS:
                    key = runs_live.ref(root, tid)
                    out.append({"ticket": tid, "key": key, "run": rec["run"], "action": "carry", "rec": rec})
                continue
            if hit is not None and tid not in noted:
                # stopped on the usage limit: note it, nothing else until the reset
                key = runs_live.ref(root, tid)
                out.append({"ticket": tid, "key": key, "run": rec["run"], "action": "limit", "info": hit,
                            "src": limitstop.rec_source(rec)})  # fmt: skip
                continue
        if tid in noted:
            continue  # held until the reset; then _resumes starts it again
        if live.get("state") != "idle" or runs.undelivered(root, tid):
            continue  # working, starting, a question on its screen, or input on the way in
        try:
            t = tickets.load(root, tid)
        except Exception:  # noqa: BLE001, S112 - a broken ticket is never acted on
            continue
        if tickets.is_hidden(t):
            continue  # Chat, Manager, no-ticket sessions: a person talks to them; never nudged or ended
        info = runwatch.describe(root, tid, rec, table)
        waits = _waits(info)
        cmds = [w for w in waits if w.get("kind") == "command"]
        hung = [w for w in cmds if _hung(w)]
        if cmds and len(hung) == len(cmds):
            # every command left is a git or gh step that should have ended long ago: it hangs (ORCH-4101)
            stop = [w for w in hung if _step_age(w) >= GIT_STOP_MINUTES * 60]
            row = {"ticket": tid, "key": _key(t), "run": rec["run"], "rec": rec, "hung": stop or hung}
            if stop:
                out.append({**row, "action": "stop_git"})
            elif (state.get(f"git:{tid}") or {}).get("run") != rec["run"]:
                out.append({**row, "action": "flag_git"})
            continue
        if cmds:
            continue  # a CI watcher, a test run or its own background helpers: it is waiting on purpose
        if _queued_pr(queue, waits):
            continue  # it waits on a pull request in the merge queue: the queue's verdict wakes it
        if bgwork.talking(root, rec, now):
            continue  # ORCH-267: a person typed to it in its window lately: never ended, restarted or nudged
        if holders.holder(root, tid) is not None:
            continue  # ORCH-2509/2510: a live session outside orch works the ticket; this helper stood down
        quiet = info.get("idle_seconds")
        if quiet is None:
            continue
        row = {"ticket": tid, "key": _key(t), "run": rec["run"], "idle_seconds": quiet, "rec": rec, "t": t}
        if room and t.get("status") in FINISHED and quiet >= ROOM_SECONDS:
            out.append({**row, "action": "end", "why": "finished"})
            continue
        if addons.scheduled_by_addon(t):
            # ORCH-4349: a role's run is over when it goes quiet; never reminded or started fresh, its
            # schedule starts the next run. Its warm session ends like a finished ticket's.
            if quiet >= (END_FINISHED_MINUTES * 60 if crowded else limit):
                out.append({**row, "action": "end", "why": "scheduled"})
            continue
        if t.get("status") in FINISHED:
            # ORCH-4721 (owner, 22 Dec): a session ends at Review, full or not
            if quiet >= min(END_FINISHED_MINUTES * 60, limit):
                out.append({**row, "action": "end", "why": "finished"})
            continue
        kinds = [w["kind"] for w in waits if w.get("kind") in WAIT_KINDS]
        if kinds:
            # a person may still answer (a mockup round): that session keeps its hour, full or not (ORCH-254)
            if quiet >= (END_WAITING_MINUTES * 60 if crowded and "person" not in kinds else limit):
                what = ", ".join(w["what"] for w in waits if w.get("kind") in WAIT_KINDS)
                out.append({**row, "action": "end", "why": "waiting", "waits": what})
            continue
        if any(w.get("kind") == "external" for w in waits):
            continue  # Waiting on something outside (R2.6): quiet, no reminder and no fresh start (#1339)
        if limitstop.active(root, now, limitstop.rec_source(rec)) is not None:
            continue  # its own account is used up: a reminder or a fresh start would only stop again
        if stopstep.by_person(rec):
            continue  # ORCH-6911: a person pressed Stop: it waits for them, never sent on or started fresh
        seen = state.get(tid) or {}
        nudged = _ts(seen.get("nudged_at")) if seen.get("run") == rec["run"] else None
        if nudged is None:
            early = _early(rec, info.get("idle_since"))
            open_steps = _open_steps(t)
            soon = OPEN_STEPS_SECONDS if open_steps else (EARLY_IDLE_MINUTES if early else IDLE_MINUTES) * 60
            if quiet >= soon:
                since = info.get("idle_since")
                out.append({**row, "action": "nudge", "since": since, "early": early, "open": open_steps})
            continue
        helper = f"agent:{rec.get('agent')}"
        moved = any(
            (_ts(h.get("at")) or 0) > nudged and (h.get("by") == helper or history.is_person_line(h))
            for h in history.lines(root, t)
        )
        if moved:
            out.append({**row, "action": "forget"})  # it did something after the reminder: a new chance
            continue
        if seen.get("early"):  # it stopped right after the start: no wait for the idle limit
            if now - nudged < EARLY_RESTART_MINUTES * 60 or quiet < EARLY_RESTART_MINUTES * 60:
                continue
        elif now - nudged < RESTART_MINUTES * 60 or quiet < max(limit - BEFORE_LIMIT, RESTART_MINUTES * 60):
            continue
        last = _ts(seen.get("restarted_at"))
        if last is not None and now - last < RESTART_EVERY:
            if not seen.get("left"):
                out.append({**row, "action": "leave"})
            continue
        out.append({**row, "action": "restart"})
    if only is not None:
        return out
    out += _resumes(root, now)
    if held_all or any(r["action"] == "limit" for r in out):
        return out  # nothing is woken while the limit holds
    woken = _wakes(root, table)
    told = {r["ticket"] for r in woken if r.get("rec")}  # goes on in its open session: not ended now
    out = [r for r in out if r["action"] != "end" or r["ticket"] not in told]
    return out + woken + _gones(root, now, state)


def _resumes(root: Path, now: float) -> list[dict]:
    """Tickets that stopped on the usage limit and may go on (it reset, the account has room again or was
    switched, or an add-on may find another account): start them again where they stood. A ticket that is
    finished, waits on something that wakes it, or is worked on again already is only forgotten."""
    out = []
    data = limitstop.read(root)
    for tid, why in limitstop.ready(root, now).items():
        row: dict = {"ticket": tid, "key": tid, "action": "resume", "why": why}
        try:
            t = tickets.load(root, tid)
        except Exception:  # noqa: BLE001 - a ticket that is gone is forgotten
            out.append({**row, "action": "unlimit"})
            continue
        row.update(key=_key(t), t=t)
        rec = runs.read(root, tid)
        own = [w for w in tickets.active_waits(t) if limitstop.own_wait(data, tid, w)]
        if own and (why != "reset" or own[0].get("kind") != "time"):
            row["w"], waits = own[0], []  # it only waits for this limit; a time that came wakes it by itself
        else:
            waits = runwatch.waiting_on(root, None, t, [])
        if t.get("status") in FINISHED or any(w.get("kind") in WAIT_KINDS for w in waits):
            out.append({**row, "action": "unlimit"})  # the answer, the time or the other ticket wakes it
            continue
        if runs.snapshot(root, rec=rec).alive:
            if why == "elsewhere" and rec.get("mode") != "live":
                continue  # the one-step run that hit the limit is still closing: the next pass
            if rec.get("mode") != "live" or limit_of(root, rec) is None:
                out.append({**row, "action": "unlimit"})  # it goes on already (a person, or a new turn)
                continue
            row["rec"] = rec
        out.append(row)
    return out


def _at_prompt(root: Path, rec: dict | None, table: list) -> bool:
    """ORCH-6967: this helper's open session only sits at its prompt, so a wait that is over is told to it at
    once. False while it works, starts, asks something on its screen, has input on the way in or a command of
    its own running, and where a person or another session has the ticket: then a later pass looks again."""
    if not rec or rec.get("mode") != "live" or rec.get("closing") or not runs.snapshot(root, rec=rec).alive:
        return False
    tid = rec["ticket"]
    if (rec.get("live") or {}).get("state") != "idle" or runs.undelivered(root, tid):
        return False
    if stopstep.by_person(rec) or holders.holder(root, tid) is not None:
        return False
    if limit_of(root, rec) is not None or limitstop.active(root, None, limitstop.rec_source(rec)) is not None:
        return False  # its account is used up: the text would only stop again
    return not any(w.get("kind") == "command" for w in _waits(runwatch.describe(root, tid, rec, table)))


def _wakes(root: Path, table: list | None = None) -> list[dict]:
    """Tickets waiting on another ticket that is finished now, or on a pull request that is merged or closed
    now (the state on the ticket's link), with no run: start them again. ORCH-6967: also one whose helper's
    session is still open at its prompt ("rec" in its row); before, it was told only after that session had
    been quiet for the idle limit, an hour, and was ended.
    Nothing else is read: no helper looks before the thing changed (ORCH-815)."""
    from orch import ticketindex

    out = []
    long: bool | None = None
    # only the files of waiting tickets: all 10,000 were read here once a minute (ORCH-5790)
    for t in ticketindex.load_where(root, lambda r: r.get("status") == "waiting"):
        if tickets.waits_for_kids(t) and tickets.children_wait(root, {**t, "status": "active"}) is None:
            out.append({"ticket": t["id"], "key": _key(t), "action": "kids", "t": t})  # ORCH-4302: missed
            continue
        ws = [w for w in tickets.active_waits(t) if w.get("kind") in ("ticket", "pr")]
        if not ws:
            continue
        held = runs.snapshot(root, t["id"]).held  # the record of a killed helper is no run (ORCH-5501)
        # ORCH-5175: only a wait set on this computer starts a helper here; one that came through sync says
        # so once on the ticket and waits for a person
        here = [w for w in ws if history.wait_here(root, t, w)]
        # ORCH-4656: any one of several waits wakes it; one that fired wins over one that only asks
        rows = [r for r in (_wake_row(root, t, w) for w in here) if r is not None]
        row = next((r for r in rows if r["action"] == "wake"), rows[0] if rows else None)
        if held:  # looked at only once its wait is over: most waiting tickets need no look at processes
            if row is None or row["action"] != "wake":
                continue
            rec = runs.read(root, t["id"])
            table = runwatch._table() if table is None else table
            if not _at_prompt(root, rec, table):
                continue
            row["rec"] = rec
        if row is not None and row["action"] == "wake" and worklimits.is_new_build(t):
            if long is None:  # ORCH-5932: read once per pass, and only when a build could start
                long = worklimits.queue_long(root) is not None
            if long:
                continue  # it keeps waiting; a later pass starts it once the merge queue is shorter
        if row is None:
            away = [w for w in ws if w not in here and _wake_row(root, t, w) is not None]
            if away:
                row = {"ticket": t["id"], "key": _key(t), "action": "synced", "t": t, "w": away[0]}
        if row is not None:
            out.append(row)
    return out


def _wake_row(root: Path, t: dict, w: dict) -> dict | None:
    """The row of _wakes for one wait on a ticket or a pull request that fired, else None."""
    if w["kind"] == "pr":
        url = str(w.get("ref") or "")
        r = tickets.pr_ref(t, url)
        st = (r or {}).get("status") or ""
        if st not in tickets.PR_FINAL:
            return None
        return {
            "ticket": t["id"], "key": _key(t), "action": "wake", "t": t, "w": w,
            "other": f"pull request {url}", "other_status": st, "kind": "pr",
        }  # fmt: skip
    seen = startwhen.look(root, t, w)  # ORCH-4060: Review or Done as the wait asks, never Dropped
    return None if seen is None else {"ticket": t["id"], "key": _key(t), "t": t, "w": w, **seen}


def synced_wait_text(key: str) -> str:
    """Why a wait that came through sync starts nothing here, and the one thing to do. None of the wait's
    own words: they are another computer's."""
    return (
        "What this ticket waited for is there, but the wait was not set on this computer, so no helper "
        f"starts by itself here. To go on here: orch run start {key}"
    )


def _wake(root: Path, row: dict) -> str | None:
    """Act on one row of _wakes: "" when it asked (or the question failed), None when it was no longer
    this pass's to start (cleared first elsewhere), else the history line of the start."""
    tid = row["ticket"]
    if row["action"] == "synced":  # ORCH-5175: said once on the ticket, nothing starts
        line = synced_wait_text(row["key"])
        said = any(isinstance(h, dict) and h.get("text") == line for h in history.lines(root, row["t"]))
        return None if said else line
    if row["action"] == "ask":
        with contextlib.suppress(Exception):
            if startwhen.ask(root, row["t"], row["w"], row["why"], row["other"], BY):
                return ""
        return None
    if not tickets.wake_wait(root, tid, row["w"], BY):  # only the fired wait goes (ORCH-4656), once
        return None
    what = (
        f"which it waited on, is {row['other_status']}"
        if row.get("kind") == "pr"
        else f"the ticket it waited on, is {startwhen.WORDS.get(row['other_status'], 'finished')}"
    )
    runs.pending_add(root, tid, BY, "event", wake_text(row, root), VIA)
    if row.get("rec") and runs.snapshot(root, tid).alive:
        with contextlib.suppress(Exception):  # not taken right now: its own wrapper types it, as every input
            runs_live.deliver(root, tid)
        return f"Told the helper: {row['other']}, {what}."
    from orch import spaces_work

    # ORCH-4502: a ticket of a space keeps to its helper limit; with no room it waits for a free one
    how = spaces_work.start_woken(root, tid, runs_live.AUTOMATION_BY, row["w"])
    return f"Started the helper again: {row['other']}, {what} ({how})."


FINISHED_LINE = "Ended the helper's session: the ticket is finished and it was quiet for {}."


def make_room(root: Path, now: float) -> list[dict]:
    """ORCH-4787: others wait in line for a free place: end each finished ticket's session that is quiet at
    its prompt for ROOM_SECONDS, by the rules of plan() (never one with a running command, input on its way
    or a person typing to it). Nothing while no start could go anyway (load, disk, the usage limit)."""
    if runs_live._held(root) is not None or runs_live.busy_words(own=True) is not None:
        return []
    out = []
    for rec in runs_live.records(root):
        tid = rec["ticket"]
        if rec.get("mode") != "live" or runs_live._status(root, tid) not in FINISHED:
            continue
        for row in plan(root, now, only=tid, room=True):
            if row["action"] != "end" or row["why"] != "finished" or not _end(root, row):
                continue
            line = FINISHED_LINE.format(runwatch.span(row.get("idle_seconds")))
            with contextlib.suppress(Exception):
                tickets.log(root, tid, line, BY)
            out.append({"ticket": tid, "key": row["key"], "action": "end", "done": True, "text": line})
    return out


def wakes(root: Path, dry_run: bool = False, now: float | None = None) -> dict:
    """ORCH-4298: only the wakes of a pass (a ticket that waits on another ticket or on a pull request), for
    the background pass that runs in every workspace (once a minute): before, only a full `orch run tend`
    (a repeat set up by hand) started them, so in most workspaces a start-after wait never fired. The same
    rules as the full pass: nothing while paused or while the usage limit holds, a ticket starts once.
    ORCH-4787: it also moves the line for a free helper place, so a free place is filled within a minute;
    "queue" says who still waits in it."""
    now = time.time() if now is None else now
    if not dry_run:  # ORCH-4802: `orch wait` sees that something here starts waiting tickets
        with contextlib.suppress(OSError):
            stamp = root.joinpath(".orch", *WAKES_PASS)
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.touch()
    if brake.paused(root) is not None:
        return {"paused": True, "actions": [], "queue": []}
    held = limitstop.active(root, now) is not None  # nothing is woken while the limit holds
    done = []
    with _lock(root, 30.0):
        state = _read_state(root)
        # ORCH-4784: also the tickets that stopped on a limit and may go on, now or on another account
        # ORCH-5709: and the started tickets whose helper is gone with tasks open
        for row in _resumes(root, now) + ([] if held else _wakes(root) + _gones(root, now, state)):
            public = {k: row[k] for k in ("ticket", "key", "action") if k in row}
            if dry_run:
                done.append({**public, "done": False})
                continue
            if row["action"] in ("settle", "continue"):
                line = _continue(root, row, state, now)
                if line:
                    with contextlib.suppress(Exception):
                        tickets.log(root, row["ticket"], line, BY)
                done.append({**public, "done": True, "text": line})
                continue
            if row["action"] == "unlimit":
                limitstop.forget(root, [row["ticket"]])
                continue
            if row["action"] == "kids":  # as in the full pass: it has no wait to clear and starts nothing
                if up := tickets.kids_finished(root, row["ticket"]):
                    done.append({**public, "done": True, "text": _kids_text(up)})
                continue
            line = _resume(root, row) or None if row["action"] == "resume" else _wake(root, row)
            if line is None:
                continue
            if line:
                with contextlib.suppress(Exception):
                    tickets.log(root, row["ticket"], line, BY)
            done.append({**public, "done": True, "text": line})
        if not dry_run:
            _forget_gones(root, state)
            _write_state(root, state)
        if (
            not dry_run and not held
        ):  # ORCH-4502: tickets waiting for a free helper of their space start once there is room
            from orch import spaces_work

            with contextlib.suppress(Exception):
                for r in spaces_work.start_line(root):
                    row = {"ticket": r["ticket"], "key": r["key"], "action": "space-line", "done": r["done"]}
                    why = " ".join(str(r.get("why") or "see the ticket").split())[:200]
                    done.append(row if r["done"] else {**row, "text": f"{NOT_FROM_SPACE_LINE}: {why}"})
            if runs_live.waiting_line(root):
                done += make_room(root, now)
                for tid in runs_live.start_waiting(root, quick=True):
                    key = runs_live.ref(root, tid)
                    done.append({"ticket": tid, "key": key, "action": "start", "done": True})
    return {"paused": False, "actions": done, "queue": queue(root)}


def line_stands(root: Path) -> bool:
    """ORCH-5790: True only when a wakes pass surely moves nothing in the line for a free helper place now:
    every start in it is held by the same rules start_waiting() asks, and no finished ticket's session could
    make room. The background pass then starts no process for it. Anything unsure is False: the pass looks."""
    from orch import spaces, spaces_work

    try:
        if any(spaces_work._line(sp) for sp in spaces.list_all(root, include_finished=False)):
            return False
        closed: list[str] = []
        line = [tid for tid, _ in runs_live.waiting_line(root, closed)]
        if closed or any(tickets.is_general(root, tid) for tid in line):
            return False
        if runs_live._held(root) is not None:
            return True
        if runs_live.busy_words(own=True) is None and any(
            r.get("mode") == "live" and runs_live._status(root, r["ticket"]) in FINISHED
            for r in runs_live.records(root)
        ):
            return False  # make_room() may end that session
        if runs_live._full(root):
            return True
        for tid in line:
            items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
            if not items or runs_live.auto_hold(root, tid, items[0]["by"]) is None:
                return False
        return True
    except Exception:  # noqa: BLE001 - cannot tell: the pass itself looks
        return False


WAKES_PASS = ("run", "wakes-pass")  # under .orch/: when the last wake pass ran
WAKES_RECENT = 300  # seconds; the pass runs once a minute


def wakes_running(root: Path) -> bool:
    """Something here starts waiting tickets (a wake pass ran just now)."""
    try:
        return time.time() - root.joinpath(".orch", *WAKES_PASS).stat().st_mtime < WAKES_RECENT
    except OSError:
        return False


def wake_text(row: dict, root: Path | None = None) -> str:
    if row.get("kind") != "pr" and root is not None:
        return startwhen.wake_text(root, row)
    if row.get("kind") == "pr":
        return (
            f"The helper watcher: {row['other']}, which you waited on, is {row['other_status']} now. "
            f"Go on with {row['key']}."
        )
    word = {"review": "in Review", "done": "Done", "dropped": "Dropped"}.get(row["other_status"], "finished")
    return (
        f"The helper watcher: {row['other']}, the ticket you waited on, is {word} now. "
        f"Go on with {row['key']}."
    )


def _end(root: Path, row: dict) -> bool:
    rec = row["rec"]
    if not runs_live._claim_close(root, rec):
        return False  # it moved meanwhile
    try:
        runs_live._close(root, rec, interrupt=False)
    except Exception:  # noqa: BLE001 - the next pass tries again
        runs_live._unclaim_close(root, rec)
        return False
    return True


def _restart(root: Path, row: dict) -> str:
    """End the idle session and start the helper fresh. Returns what came of the start in plain words."""
    tid, t = row["ticket"], row["t"]
    if not _end(root, row):
        return ""
    runs.pending_add(root, tid, BY, "event", restart_text(t), VIA)
    try:
        r = runs.start(root, tid, runs_live.AUTOMATION_BY, fresh=True)
    except runs.Busy:
        return "it waits in line for a free slot"
    except Exception as e:  # noqa: BLE001 - the reason goes into the history
        return f"it could not start: {e}"
    return f"run {r['run']}"


def _carry(root: Path, row: dict, now: float) -> str:
    """ORCH-642: the session waits at the limit and the account changed: mark it at its prompt (the tool
    ended the turn without the Stop hook) and send it on. The hold is lifted: the new account has room."""
    tid, rec = row["ticket"], row["rec"]
    runs_live._set_state(root, tid, rec["run"], "idle")
    limitstop.forget(root, [tid])
    limitstop.lift(root, now)
    r = runs_live.send(root, tid, BY, limitstop.switched_text())
    later = "" if r.get("delivered") else " It goes in when the session takes input."
    line = "Sent the helper on: the account was switched while it waited at the usage limit."
    return line + later + _by(now)


def _by(now: float) -> str:
    """ORCH-948: name the workspace that switched, when this computer's switch log has a recent one."""
    row = limitstop.computer_switch()
    at = _ts(row.get("at") if isinstance(row.get("at"), str) else None)
    if at is None or now - at > limitstop.COMPUTER_SWITCH_FRESH:
        return ""
    return f" Account switched by {str(row.get('name') or 'another workspace')[:80]}."


SWITCH_KEY = "computer-switch"


def _computer_switch(root: Path, state: dict, now: float) -> list[dict]:
    """ORCH-943: another workspace's Usage (or this one's) switched the account on this computer. The logins
    belong to the computer, so the new account has room for every workspace: lift the limit hold here, and
    each noted ticket gets one line saying who switched. Sessions that stopped with "login changed" are
    carried on by plan()."""
    row = limitstop.computer_switch()
    n = row.get("n")
    if not isinstance(n, int):
        return []
    seen = (state.get(SWITCH_KEY) or {}).get("n")
    state[SWITCH_KEY] = {"n": n}
    if seen == n:
        return []
    if seen is None:  # the first look here: only a switch from the last minutes counts
        first = _ts(row.get("at") if isinstance(row.get("at"), str) else None)
        if first is None or now - first > limitstop.COMPUTER_SWITCH_FRESH:
            return []
    at = _ts(row.get("at") if isinstance(row.get("at"), str) else None)
    ticks = limitstop.read(root).get("tickets") or {}
    # only helpers held before that switch: a hold noted after it is about the new account's own limit
    data = limitstop.read(root)
    ticks = {t: v for t, v in ticks.items() if limitstop.on_switched_login(data, t)}
    noted = [t for t, v in ticks.items() if at is not None and (_ts_num(v) or 0) < at + 1]  # whole seconds
    if not noted:
        return []
    if len(noted) < len(ticks):  # a newer hold stays: start only the older ones again, one by one
        limitstop.forget(root, noted)
        for tid in noted:
            runs.pending_add(root, tid, BY, "event", limitstop.computer_switched_text(row), VIA)
        return [_restart_after_switch(root, tid, row) for tid in noted]
    limitstop.lift(root, now)
    line = limitstop.computer_switched_text(row)
    out = []
    for tid in noted:
        with contextlib.suppress(Exception):
            tickets.log(root, tid, line, BY)
        out.append(
            {"ticket": tid, "key": runs_live.ref(root, tid), "action": "switched", "done": True, "text": line}
        )
    return out


def _ts_num(v: object) -> float | None:
    at = v.get("at") if isinstance(v, dict) else None
    return float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None


def _restart_after_switch(root: Path, tid: str, row: dict) -> dict:
    """A ticket held before the switch, while a newer hold stays for the others: start it again on its own."""
    try:
        r = runs.start(root, tid, runs_live.AUTOMATION_BY)
        how = f"run {r['run']}"
    except runs.Busy:
        how = "it waits in line for a free slot"
    except Exception as e:  # noqa: BLE001 - the reason goes into the history
        how = f"it could not start: {e}"
    line = f"{limitstop.computer_switched_text(row)} ({how})"
    with contextlib.suppress(Exception):
        tickets.log(root, tid, line, BY)
    return {"ticket": tid, "key": runs_live.ref(root, tid), "action": "switched", "done": True, "text": line}


def _resume(root: Path, row: dict) -> str:
    """Start a ticket again after the usage limit reset (ending its session first when it still sits at the
    limit). Returns the history line, or "" when its session could not be ended (the next pass tries
    again)."""
    tid = row["ticket"]
    if row.get("rec") and not _end(root, row):
        return ""
    # ORCH-5175: asked before the wait is cleared (clearing forgets it): was it set on this computer?
    here = bool(row.get("w")) and history.wait_here(root, row.get("t"), row["w"])
    if row.get("w") and not tickets.clear_wait_if(root, tid, row["w"], BY):
        return ""  # someone else ended that wait first and starts it
    data = limitstop.read(root)
    entry = (data.get("tickets") or {}).get(tid) or {}
    words = limitstop.why_words(data, tid, row["why"])
    limitstop.forget(root, [tid])
    if "wait" not in entry:  # else that line already waits for the next start
        runs.pending_add(root, tid, BY, "event", limitstop.resume_text(row["key"], words), VIA)
    try:
        r = runs.start(root, tid, runs_live.AUTOMATION_BY)
        how = f"run {r['run']}"
    except runs.Busy:
        how = "it waits in line for a free slot"
    except Exception as e:  # noqa: BLE001 - the reason goes into the history
        if row.get("w"):
            _wait_again(root, tid, row["w"], here)
        if row["why"] == "elsewhere":  # no other account has room: it goes on when its own one does
            wait = tickets.load(root, tid).get("waiting_on")
            limitstop.kept(root, tid, entry, wait if isinstance(wait, dict) else {})
            return f"No other account could take it yet: {e}"
        how = f"it could not start: {e}"
    return f"Started the helper again: {words} ({how})."


def _wait_again(root: Path, tid: str, w: dict, here: bool) -> None:
    """The start failed after its wait was cleared: the wait is back (unless the start set its own), so its
    time still wakes the ticket and it is never left with nothing that starts it. here: it was a wait set on
    this computer before it was cleared, so it is one again (ORCH-5175; one that came through sync stays
    one that starts nothing by itself)."""

    def op(t):
        if t.get("waiting_on") or t.get("status") in FINISHED:
            return tickets.NO_WRITE
        t["status"], t["waiting_on"] = "waiting", w
        if here:
            history.created("waits", w)
        tickets.add_history(t, BY, "Waiting again: the helper could not start")

    with contextlib.suppress(Exception):
        tickets.apply_op(root, tid, op, by=BY)


def run(root: Path, dry_run: bool = False, now: float | None = None, alone: bool = False) -> dict:
    """One pass: {"paused": bool, "actions": [...], "queue": [...]}. dry_run only says what it would do.
    The pass holds the tend lock, so a live wrapper's own look (tend_own) never reminds the same helper.
    alone (orch's own pass, ownpasses): never next to another pass; {"busy": True} when one is at work."""
    with _lock(root, 30.0) as got:  # not had in time: the pass goes on (a wrapper only skips its look)
        if alone and not got:
            return {"paused": False, "busy": True, "actions": [], "queue": []}
        return _run(root, dry_run, now)


def _run(root: Path, dry_run: bool, now: float | None) -> dict:
    now = time.time() if now is None else now
    if not dry_run:
        chatkeys.settle(root, now)  # also while paused: a password that is over is never kept for longer
        with contextlib.suppress(Exception):  # ORCH-6766: a Mac keeps what killed limited runs left behind
            from orch import sandbox_procs

            sandbox_procs.sweep(seconds=1.0)
    if brake.paused(root) is not None:
        return {"paused": True, "actions": [], "queue": queue(root)}
    from orch import managerroles, ownpasses

    if managerroles.stopped(root, "watcher"):  # a person switched the role off: a repeat's pass too
        return {"paused": False, "off": True, "actions": [], "queue": queue(root)}
    state = _read_state(root)
    done = []
    if not dry_run:
        done += _computer_switch(root, state, now)
        done += _lift_holds(root, now)
        done += _free_stale_claims(root, now)
        done += _clear_dead(root, now)
    rows = plan(root, now)
    for row in rows:
        tid, action = row["ticket"], row["action"]
        public = {k: row[k] for k in ("ticket", "key", "action", "idle_seconds") if k in row}
        quiet = runwatch.span(row.get("idle_seconds"))
        if dry_run:
            done.append({**public, "done": False})
            continue
        line = ""
        if action == "limit":
            if limitstop.note(root, tid, row["info"], now, row.get("src")):
                line = limitstop.stopped_text(row["info"])
        elif action == "unlimit":
            limitstop.forget(root, [tid])
        elif action == "account":
            line = runs_live.answer_account(root, tid, row["run"]) or ""
            if line:
                from orch import managerparts

                managerparts.did(root, "account", "Answered the account question of its helper", tid)
        elif action == "carry":
            line = _carry(root, row, now)
            state[f"carry:{tid}"] = {"run": row["run"], "at": _iso(now)}
        elif action == "resume":
            line = _resume(root, row)
        elif action == "end" and _end(root, row):
            if row["why"] == "finished":
                line = FINISHED_LINE.format(quiet)
            elif row["why"] == "scheduled":
                line = (
                    f"Ended the helper's session: its run is over and it was quiet for {quiet}; the next run "
                    "starts on schedule."
                )
            else:
                line = (
                    f"Ended the helper's session while it waits on {row['waits']} (quiet for {quiet}); it "
                    "continues when that comes."
                )
            state.pop(tid, None)
        elif action == "nudge":
            line = _nudge(root, row, state, now)
        elif action == "flag_git":
            state[f"git:{tid}"] = {"run": row["run"], "at": _iso(now)}
            what = ", ".join(w["what"] for w in row["hung"])
            line = (
                f"The helper is idle while a git step still runs: {what}. It has likely hung; orch stops it "
                f"after {GIT_STOP_MINUTES} min."
            )
        elif action == "stop_git":
            stopped = _stop_hung(row)
            if stopped:
                line = (
                    f"Stopped a git step that hung with the helper idle: {', '.join(stopped)}. The helper's "
                    "slot is free again."
                )
        elif action == "stop_watcher":
            stopped = _stop_watchers(row)
            if stopped:  # no ticket line: the agent tool may start a new one, ended again later
                text_ = f"Ended the helper's git file watcher (running {', '.join(stopped)})."
                done.append({**public, "done": True, "text": text_})
            continue
        elif action == "stop_tool_git":
            stopped = _stop_seen(row["tool_git"], _old_tool_git(row["rec"], runwatch._ps_rows()))
            if stopped:  # no ticket line: the tool's own step, not the helper's work
                text_ = f"Stopped a hung git step of the helper's own tool (running {', '.join(stopped)})."
                from orch import managerparts

                managerparts.did(root, "git", text_.rstrip("."), tid)
                done.append({**public, "done": True, "text": text_})
            continue
        elif action == "forget":
            state.pop(tid, None)
        elif action in ("settle", "continue"):
            line = _continue(root, row, state, now)
            if not line:
                done.append({**public, "done": True, "text": ""})
                continue
        elif action == "kids":
            if up := tickets.kids_finished(
                root, tid
            ):  # its last sub-ticket was finished while it was set Waiting
                done.append({**public, "done": True, "text": _kids_text(up)})
            continue
        elif action in ("ask", "wake", "synced"):
            line = _wake(root, row)
            if line is None:
                continue  # ORCH-4060: another pass or a click cleared it first and starts it: never twice
            if not line:
                done.append({**public, "done": True, "text": ""})  # asked: the question is the ticket's line
                continue
        elif action == "leave":
            state[tid] = {**state.get(tid, {}), "left": True}
            line = (
                "The helper is idle again after a reminder, and it was already started fresh in the last "
                f"{RESTART_EVERY // 3600} hours: left for a person."
            )
        elif action == "restart":
            how = _restart(root, row)
            if how:
                state[tid] = {"restarted_at": _iso(now)}
                line = (
                    f"Started the helper fresh: it stayed idle for {quiet} after a reminder and nothing "
                    f"changed ({how})."
                )
        if line:
            with contextlib.suppress(Exception):
                tickets.log(root, tid, line, BY)
        if line or action in ("forget", "unlimit"):
            done.append({**public, "done": True, "text": line})
    # tickets whose state is about a run that no longer exists: keep a restart time, drop the rest
    live_runs = {r["ticket"]: r["run"] for r in runs_live.records(root)}
    _forget_gones(root, state)
    for tid in list(state):
        s = state[tid]
        if tid.startswith("gone:"):
            continue
        if tid.startswith(("carry:", "own:", "git:")):
            if live_runs.get(tid.partition(":")[2]) != s.get("run"):
                state.pop(tid)
            continue
        if tid.startswith("stops:"):  # the count is the ticket's, over its runs: it goes with the work
            of = tid.partition(":")[2]
            if of not in live_runs and runs_live._status(root, of) in (None, *FINISHED):
                state.pop(tid)
            continue
        if "nudged_at" in s and live_runs.get(tid) != s.get("run"):
            if "restarted_at" in s:
                state[tid] = {"restarted_at": s["restarted_at"]}
            else:
                state.pop(tid)
        elif "restarted_at" in s and now - (_ts(s["restarted_at"]) or 0) > RESTART_EVERY:
            state.pop(tid)
    if not dry_run:
        _write_state(root, state)
        started = runs_live.start_waiting(root)
        for tid in started:
            with contextlib.suppress(Exception):
                done.append({"ticket": tid, "key": runs_live.ref(root, tid), "action": "start", "done": True})
    # ORCH-507: after the line, the dispatcher fills free places up to its target (off unless the owner
    # turned it on)
    try:
        disp = dispatcher.run(root, dry_run=dry_run, now=now)
    except Exception as e:  # noqa: BLE001 - a broken dispatcher never stops the watcher's own pass
        disp = {"on": True, "error": str(e)}
    if not dry_run:
        ownpasses.note_ran(root, "watcher")
    return {"paused": False, "actions": done, "queue": queue(root), "dispatcher": disp}


def _free_stale_claims(root: Path, now: float) -> list[dict]:
    """ORCH-4073: a claim made by hand whose session or job is gone (runs.stale_hand_claim) no longer holds
    its ticket from the dispatcher below; a ticket still Working is Ready again."""
    out = []
    for rec in runs_live.records(root):
        tid = rec["ticket"]
        try:
            line = runs.stale_hand_claim(root, tid, now)
        except Exception:  # noqa: BLE001 - one broken record never stops the watcher's own pass
            continue
        if not line:
            continue
        # input that waits stays queued for the next start; left Working for it, the orphan sweep moved the
        # ticket minutes later saying no helper had ever started (ORCH-3558)
        runs.settle(root, tid, BY, say=False, ignore_input=True)
        with contextlib.suppress(Exception):
            tickets.log(root, tid, line, BY)
        key = runs_live.ref(root, tid)
        out.append({"ticket": tid, "key": key, "action": "free", "done": True, "text": line})
    return out


def _clear_dead(root: Path, now: float) -> list[dict]:
    """ORCH-4860: the records of helpers killed more than a day ago go (runs.clear_dead)."""
    out = []
    for rec in runs_live.records(root):
        tid = rec["ticket"]
        try:
            if not runs.clear_dead(root, tid, BY, now):
                continue
        except Exception:  # noqa: BLE001 - one broken record never stops the watcher's own pass
            continue
        key = runs_live.ref(root, tid)
        line = "Took a helper that ended more than a day ago off the list."
        out.append({"ticket": tid, "key": key, "action": "clear", "done": True, "text": line})
    return out


def _lift_holds(root: Path, now: float) -> list[dict]:
    """ORCH-4047: a start hold an add-on put on a ticket (startask.hold) ends after startask.HOLD_S, so the
    dispatcher below may start the ticket (and that start asks the add-ons again)."""
    from orch import startask

    try:
        lines = startask.expire(root, now)
    except Exception:  # noqa: BLE001 - a broken add-on never stops the watcher's own pass
        return []
    out = []
    for line in lines:
        key, _, why = line.partition(": ")
        out.append(
            {"ticket": None, "key": key, "action": "lift", "done": True, "text": f"no longer held: {why}"}
        )
    return out


def _nudge(root: Path, row: dict, state: dict, now: float) -> str:
    """Send the idle helper its reminder (or, with open steps, send it on); the history line."""
    tid, quiet = row["ticket"], runwatch.span(row.get("idle_seconds"))
    early = bool(row.get("early"))
    up = ""
    n = 0
    if row.get("open"):
        n = int((state.get(f"stops:{tid}") or {}).get("n") or 0) + 1
        state[f"stops:{tid}"] = {"n": n}
        if n >= 2:
            up = _move_up(root, tid, n)
    text = nudge_text(root, row["t"], row["idle_seconds"], row.get("since"), early)
    runs_live.send(root, tid, BY, text)
    # the time of the last fresh start stays: one fresh start per RESTART_EVERY, also for the run it started
    kept = {k: v for k, v in (state.get(tid) or {}).items() if k == "restarted_at"}
    state[tid] = {**kept, "run": row["run"], "nudged_at": _iso(now), **({"early": True} if early else {})}
    if row.get("open"):
        return f"Sent the helper on: it stopped with open tasks (idle for {quiet}, stop {n})." + up
    return f"Reminded the helper: idle for {quiet} with nothing running" + (
        ", right after its start." if early else "."
    )


OWN_NUDGES = 3  # the live wrapper sends one helper on at most this often per run; then the repeat or a person


def _lock(root: Path, wait: float):
    return procs.file_lock(runs.run_dir(root) / "tend.lock", wait)


def tend_own(root: Path, tid: str, run: str, now: float | None = None) -> str | None:
    """ORCH-2509: the live wrapper's own look at its session, so a helper idle with open steps is sent on by
    default, with no repeat set up. Only that one thing (ORCH-318's send-on, the same rules as `orch run
    tend`: no question, no wait, nothing running, nobody typing, no outside session holding the ticket);
    ends, fresh starts and wakes stay with the repeat's pass. At most OWN_NUDGES per run. Nothing while
    automation is paused. Returns the history line, if it sent one."""
    now = time.time() if now is None else now
    if brake.paused(root) is not None:
        return None
    with _lock(root, 0.5) as got:
        if not got:
            return None  # a pass runs right now: it does the same
        state = _read_state(root)
        own = state.get(f"own:{tid}") or {}
        count = int(own.get("n") or 0) if own.get("run") == run else 0
        line = None
        for row in plan(root, now, only=tid):
            if row.get("run") != run:
                continue
            if row["action"] == "forget":
                state.pop(tid, None)
            elif row["action"] == "nudge" and row.get("open") and count < OWN_NUDGES:
                line = _nudge(root, row, state, now)
                state[f"own:{tid}"] = {"run": run, "n": count + 1}
        _write_state(root, state)
    if line:
        with contextlib.suppress(Exception):
            tickets.log(root, tid, line, BY)
    return line


def queue(root: Path) -> list[dict]:
    """Tickets waiting in line for a free slot, in the order they will start."""
    return [
        {"ticket": tid, "key": runs_live.ref(root, tid), "priority": p}
        for tid, p in runs_live.waiting_line(root)
    ]


def _kids_text(t: dict) -> str:
    """A permanent ticket went back to where it was, never to Review (ORCH-7035)."""
    done = "All its sub-tickets are finished"
    return tickets.KIDS_DONE if t.get("status") == "review" else f"{done}; {tickets.RESTS}"


NOT_FROM_SPACE_LINE = "not started from its space's line for a free helper"
WORDS = {
    "end": "ended",
    "ask": "asked what to do (what it waited on was dropped or is gone)",
    "space-line": "started from its space's line for a free helper",
    "nudge": "reminded",
    "restart": "started fresh",
    "leave": "left for a person",
    "wake": "goes on (what it waited on is finished)",
    "kids": "moved on (all its sub-tickets are finished)",
    "synced": "not started: its wait was not set on this computer",
    "limit": "held until the usage limit resets",
    "resume": "started again (the usage limit reset)",
    "carry": "sent on (the account was switched at the usage limit)",
    "switched": "no longer held (the account was switched on this computer)",
    "account": "sent on (its question about the account answered)",
    "flag_git": "noted: a git step seems to hang",
    "stop_git": "a hung git step stopped",
    "stop_watcher": "its git file watcher ended (over 10 min)",
    "stop_tool_git": "a hung git step of its own tool stopped (over 20 min)",
    "settle": "back in To do (its helper is gone)",
    "continue": "continued (its helper had stopped with tasks open)",
}


def text(result: dict, dry_run: bool = False) -> str:
    if result["paused"]:
        return "Automation is paused here: the helper watcher did nothing. Turn it back on: orch resume."
    if result.get("off"):
        return "The helper watcher is switched off here. Turn it on: orch manager may helpers alone"
    lines = []
    for a in result["actions"]:
        if a["action"] in ("forget", "unlimit"):
            continue
        if a["action"] == "start":
            lines.append(f"{a['key']}: started from the line")
        elif dry_run:
            lines.append(f"{a['key']}: would be {WORDS.get(a['action'], a['action'])}")
        else:
            said = NOT_FROM_SPACE_LINE if a["action"] == "space-line" and a.get("done") is False else None
            lines.append(f"{a['key']}: {a.get('text') or said or WORDS.get(a['action'], a['action'])}")
    if result["queue"]:
        lines.append(
            "Waiting in line: " + ", ".join(f"{q['key']} ({q['priority']})" for q in result["queue"])
        )
    disp = result.get("dispatcher") or {}
    if disp.get("error"):
        lines.append(f"Dispatcher: could not work out what to start: {disp['error']}")
    elif disp.get("on"):
        lines.append(dispatcher.text(disp, dry_run))
    return "\n".join(lines) or "All helpers are fine: nothing to do."
