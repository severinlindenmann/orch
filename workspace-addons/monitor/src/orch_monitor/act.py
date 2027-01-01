"""What happens when a rule fires, inside the guard rails (concept §4, §10, §11.3; owner q3, q4, q10).

    tell         an alert on Home (and the phone for nearly-full disks; never for holds, ORCH-4565); a line on the
                 ticket it names
    suggest      a proposal card on Home with one button (stop these programs / clean this entry), a line on the
                 starter's ticket; nothing changes until a person (or the helper, for its own run) presses it
    hold_starts  new helper starts wait (`orch monitor before-start`), lifted by itself when the rule clears;
                 the tickets it held go back from Waiting then (loop.lift_waits, ORCH-4047)
    lower        the programs a helper started get less processor until the rule goes or a person gives it back
                 (lower.py; macOS); told once per episode, applied to new matching programs on every look
    stop         the programs a helper started: polite stop (SIGTERM / taskkill) first, force after 20 s,
                 children first; a notice on the ticket that started them
    clean        one catalogue entry (catalogue.py), never a path

Guard rails, all of them always:
    - try run first: a stop or clean rule in state "trying" only records what it would do (audit + rule card);
    - only programs orch started (launch records, start time checked right before the signal), unless a person
      allowed this one rule wider; never the protected list (owned.protected);
    - at most 3 actions an hour per rule and 10 stops an hour on the computer; a rule that hits its limit in two
      episodes in a row goes back to "trying" (self-brake);
    - `orch pause` stops every stop and clean (never a hold: a full disk must still hold new starts);
    - one action at a time on the computer (store.action_lock);
    - the intent is written to the audit log before acting and the result after; a post-check follows on the
      next look;
    - one action, then a gap: inside one episode a stop or clean acts (or looks for what it would take) again only
      after act_gap (5 minutes, or the rule's `for` when longer), never on every look;
    - while an action runs, Monitor keeps saying it is alive (store.busy), so a long clean never lifts a hold.
"""

from __future__ import annotations

import os
import secrets
import signal
import subprocess
from pathlib import Path

from . import catalogue, lower, owned, store, targets, words
from .judge import pick, worse
from .rules import kind_of

GRACE_S = 20  # polite stop, then force
HOUR = 3600
MACHINE_STOPS_PER_HOUR = 10
ACT_GAP_S = 300  # inside one episode: at least this long between two goes at a stop or clean
BY = "agent:monitor"
PROPOSAL_TTL_S = 24 * HOUR  # an open suggestion older than this is dropped and can not be run


# ---------------------------------------------------------------- orch calls (patched in tests)


def orch_call(root: Path, args: list[str], timeout: float = 30) -> tuple[int, str]:
    """Run `orch <args>` for this workspace (the public CLI is the only way an add-on changes a ticket)."""
    from orch.procs import orch_cmd

    try:
        r = subprocess.run(
            [*orch_cmd(), *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__
    return r.returncode, r.stdout


def notice(root: Path, ticket: str | None, text: str) -> bool:
    """One line in the ticket's history ("Monitor stopped 3 Simulator programs this ticket's helper started")."""
    if not ticket:
        return False
    rc, _ = orch_call(root, ["log", ticket, text[:400], "--by", BY, "--json"])
    return rc == 0


def paused(root: Path) -> bool:
    try:
        from orch import brake
    except ImportError:  # no core brake: never paused
        return False
    try:
        return brake.paused(Path(root)) is not None
    except Exception:  # noqa: BLE001 - a pause file that cannot be read counts as paused: fail closed (R8.6)
        return True


# ---------------------------------------------------------------- limits


def act_gap(rule: dict) -> float:
    """Seconds between two goes of one stop or clean rule on one target inside one episode."""
    try:
        f = float(rule["when"].get("for") or 0)
    except (TypeError, ValueError):
        f = 0.0
    return max(float(ACT_GAP_S), f)


def _cwds(ctx):
    """The folders programs run in, asked once per look (lsof can take long) and shared by every clean rule."""
    cache = getattr(ctx, "cache", None)
    if cache is None:
        return catalogue.process_dirs()
    if "cwds" not in cache:
        cache["cwds"] = catalogue.process_dirs()
    return cache["cwds"]


def _recent(times: list, now: float) -> list:
    return [t for t in times if isinstance(t, (int, float)) and now - t < HOUR]


def room(rule: dict, rs: dict, st: dict, now: float, stop: bool) -> str | None:
    """Why no action may happen now, or None."""
    if len(_recent(rs.get("actions", []), now)) >= rule["limits"]["per_hour"]:
        return "limit"
    if stop and len(_recent(st.get("machine_stops", []), now)) >= MACHINE_STOPS_PER_HOUR:
        return "machine limit"
    return None


def note_limit(root: Path, rule: dict, rs: dict, ep: dict) -> str | None:
    """Count a limit hit once per episode; on the second episode in a row the rule goes back to trying."""
    if ep.get("limit_counted"):
        return None
    ep["limit_counted"] = True
    rs["limit_hits"] = rs.get("limit_hits", 0) + 1
    if rs["limit_hits"] >= 2 and rule["state"] == "on":
        # only a person turns a braked rule on again (ORCH-3577)
        set_state(root, rule, "trying", None if rule.get("builtin") else {"braked": True})
        rs["limit_hits"] = 0
        return "trying"
    return None


def set_state(root: Path, rule: dict, state: str, extra: dict | None = None) -> dict:
    if rule.get("builtin"):
        store.set_builtin(root, rule["id"], {"state": state, **(extra or {})})
    else:
        rule = {**rule, "state": state, **(extra or {})}
        store.save_rule(root, rule)
    return {**rule, "state": state, **(extra or {})}


# ---------------------------------------------------------------- signals


def _taskkill_args(exe: str, pid: int, force: bool) -> list[str]:
    """One program only, never its tree (/T): its children are stopped one by one, each after its own start-time
    and protected checks, like on macOS and Linux (ORCH-3991)."""
    return [exe, "/PID", str(pid)] + (["/F"] if force else [])


def _signal(pid: int, force: bool) -> bool:
    if os.name == "nt":
        try:
            from orch import safegit

            exe = safegit.taskkill_exe()
        except Exception:  # noqa: BLE001
            exe = None
        if not exe:
            return False
        args = _taskkill_args(exe, pid, force)
        try:
            return subprocess.run(args, capture_output=True, timeout=20, check=False).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
        return True
    except (ProcessLookupError, PermissionError):
        return False


WINDOWS = os.name == "nt"
_still_same = owned.still_same  # tests patch these names
_send = _signal


def stop_programs(members: list[dict], table, helper_pids: set, now: float) -> list[dict]:
    """Politely stop these programs and what they started (children first), each only after its start time is
    checked again. Returns [{pid, start, name, memory_gb, ok}]; the force follows later (pending). On Windows a
    refused polite stop of a program that still runs is ok too: the force step stops a console program there."""
    done = []
    by_pid = {p.pid: p for p in table}
    for m in members:
        group = [m] + [
            {
                "pid": c.pid,
                "start": owned.started_at(c, now),
                "name": c.name,
                "memory_gb": round(c.rss_mb / 1024, 2),
                "ticket": m.get("ticket"),  # whose helper started it: the notice counts what was stopped
            }
            for c in owned.below([m["pid"]], table)
            if not owned.protected(c, helper_pids) and (m.get("ticket") or not owned.open_app(c))
        ]
        for g in reversed(group):  # children first
            p = by_pid.get(g["pid"])
            if p is None or owned.protected(p, helper_pids) or g.get("start") is None:
                continue
            if not _still_same(g["pid"], g["start"]):
                done.append({**g, "ok": False, "why": "not the same program any more"})
                continue
            sent = _send(g["pid"], False)
            # Windows: taskkill without /F is refused by console programs ("can only be terminated forcefully").
            # Such a program, when it still runs, waits for the force step (its start time is checked again then).
            ok = sent or (WINDOWS and _still_same(g["pid"], g["start"]))
            done.append({**g, "ok": ok})
    return done


def force_pending(st: dict, now: float) -> list[dict]:
    """Programs that ignored the polite stop for GRACE_S: forced now (after the same start-time check)."""
    out = []
    keep = {}
    for key, p in st.get("pending_stops", {}).items():
        if now < p["force_at"]:
            keep[key] = p
            continue
        if _still_same(p["pid"], p["start"]):
            out.append({**p, "forced": _send(p["pid"], True)})
    st["pending_stops"] = keep
    return out


# ---------------------------------------------------------------- one decision


def _alert_key(rule: dict, target: dict) -> str:
    return f"{rule['id']}|{target['key']}"


def _starter(rule: dict, target: dict) -> str | None:
    t = rule.get("tell", "home")
    if t == "starter":
        return target.get("ticket")
    if t == "home":
        return None
    return t


SAID = {  # a metric in a person's words: its inner name is never shown (ORCH-5390: "Main disk free_gb 9.9 GB")
    "cpu_pct": "{v}% processor use", "memory_pct": "{v}% memory used", "load_per_core": "processor load {v} per core",
    "helpers": "{v} helpers running", "swap_gb": "{v} GB swap in use", "down": "not answering",
    "file_events_gb": "{v} GB held by the macOS service that notes file changes",
    "free_gb": "{v} GB free", "free_pct": "{v}% free", "days_to_full": "full in {v} days",
    "size_gb": "{v} GB in size", "count": "{v} found", "can_go_gb": "{v} GB can go", "memory_gb": "{v} GB of memory",
    "oldest_min": "oldest running {v} minutes", "leftover": "{v} left behind",
}  # fmt: skip


def said(metric: str, value) -> str:
    """'9.9 GB free' for free_gb 9.9."""
    v = f"{round(value, 1):g}" if isinstance(value, float) else str(value)  # 172.0 -> '172'
    words = SAID.get(metric, "{v}")
    if v == "1":
        words = words.replace("helpers", "helper").replace("days", "day").replace("minutes", "minute")
    return words.format(v=v)


def _words(rule: dict, target: dict, value) -> str:
    return f"{rule['title']}: {target['label']} {said(rule['when']['metric'], value)}"


def _proposal(st: dict, rule: dict, target: dict, now: float, busy: dict | None = None) -> dict | None:
    """A proposal a person (or the helper, for its own run) can press: stop these programs or clean this entry."""
    kind = kind_of(rule["watch"])
    pid = "s_" + secrets.token_hex(4)
    offer = rule["then"].get("offer", "stop")
    if offer == "lower" and lower.cannot():
        return None
    if busy:  # a rule on the whole computer: the programs of the busiest ticket
        target = {**target, "ticket": busy["ticket"], "members": busy["members"]}
    members = (_may_lower if offer == "lower" else _may_stop)(rule, target.get("members") or [])
    if (kind == "programs" or busy) and members:
        prop = {
            "verb": offer,
            "rule": rule["id"],
            "target": target["key"],
            "ticket": target.get("ticket"),
            "members": [
                {k: m.get(k) for k in ("pid", "start", "name", "memory_gb", "ticket", "gone")} for m in members
            ][:200],
            "made": now,
        }
    elif kind == "folders" and target["label"] in catalogue.ENTRIES:
        prop = {"verb": "clean", "rule": rule["id"], "target": target["key"], "entry": target["label"], "made": now}
    else:
        return None
    st["proposals"][pid] = prop
    for old in sorted(st["proposals"], key=lambda k: st["proposals"][k].get("made", 0))[:-100]:
        st["proposals"].pop(old, None)  # at most 100 open proposals
    return {"id": pid, **prop}


def expired(prop: dict, now: float) -> bool:
    made = prop.get("made")
    return isinstance(made, (int, float)) and now - made > PROPOSAL_TTL_S


def drop_proposals(root: Path, st: dict, now: float) -> list[str]:
    """Drop open suggestions whose rule is no longer firing for that target, or that are older than 24 h. The alert
    that pointed at one keeps its words but loses the button. Returns the dropped ids."""
    episodes = st.get("episodes", {})
    gone = []
    for pid, prop in list(st["proposals"].items()):
        firing = bool((episodes.get(f"{prop.get('rule')}|{prop.get('target')}") or {}).get("firing"))
        if firing and not expired(prop, now):
            continue
        st["proposals"].pop(pid)
        for a in st.get("alerts", {}).values():
            if a.get("proposal") == pid:
                a.pop("proposal", None)
                a.pop("verb", None)
        store.audit(
            root,
            {
                "rule": prop.get("rule"),
                "target": prop.get("target"),
                "proposal": pid,
                "do": "dropped",
                "why": "older than 24 hours" if firing else "the rule is not firing any more",
            },
        )
        gone.append(pid)
    return gone


def _may_stop(rule: dict, members: list[dict]) -> list[dict]:
    """The programs this rule may stop: with a launch record or from a deleted copy, any only when a person allowed
    the rule wider."""
    return members if rule.get("wide") else [m for m in members if m.get("ticket") or m.get("gone")]


def _may_lower(rule: dict, members: list[dict]) -> list[dict]:
    """The programs this rule may slow down: with a launch record, any only when a person allowed the rule wider."""
    return members if rule.get("wide") else [m for m in members if m.get("ticket")]


def would_stop(rule: dict, target: dict, st: dict) -> list[dict]:
    """The programs of one target a stop rule would stop now: the loop's go and `orch monitor dry-run` both ask
    here, so a dry run and a try run tell the person the same thing."""
    going = st.get("pending_stops", {})  # asked to stop already: never asked twice, and they do not count
    left = [m for m in target.get("members") or [] if f"{m['pid']}:{m['start']}" not in going]
    return _may_stop(rule, pick(left, rule["then"].get("pick", "all"), rule["then"].get("keep", 0)))


def _what_stop(victims: list[dict]) -> dict:
    return {
        "names": sorted({m["name"] for m in victims}),
        "count": len(victims),
        "memory_gb": round(sum(m.get("memory_gb") or 0 for m in victims), 2),
    }


def _what_clean(entry: str, cands: list) -> dict:
    return {
        "entry": entry,
        "count": len(cands),
        "gb": round(sum(c.size_bytes for c in cands) / catalogue.GB, 2),
        "paths": [c.path for c in cands][:20],
    }


def carry_out(
    root: Path,
    rule: dict,
    st: dict,
    do: str,
    what: dict,
    things: list,
    table,
    helper_pids: set,
    now: float,
    why: str,
    target: str,
) -> tuple[dict, list[str]] | None:
    """The one place an action happens, for a rule's own look (handle) and for a pressed suggestion (run_proposal):
    the action lock, the intent line in the audit log first, the stop or the clean, the notice on each ticket, and the
    records the limits read (the rule's actions this hour, the computer's stops this hour, the programs asked to
    stop). `things` are the programs to stop or the catalogue entries to clean. None when another action runs.
    The caller checked pause and the limits (`room`) before."""
    with store.action_lock(root) as got:
        if not got:
            return None
        _write(root, [{"rule": rule["id"], "target": target, "do": do, "intent": True, **what}])
        with store.busy(root):
            res, tickets = _act(root, do, what, things, table, helper_pids, st, now, why)
        own = rule.get("ticket")
        if own and own not in tickets and (res.get("stopped") or res.get("cleaned")):
            # every action is told on a ticket (ORCH-3577): a clean, or a wider stop of programs no ticket started,
            # goes on the ticket of the rule's helper
            notice(root, own, _rule_line(rule, do, res))
            tickets = [*tickets, own]
        if do != "stop" or res["stopped"]:  # a stop that stopped nothing is no action of the rule (ORCH-3825)
            rs = st["rules"].setdefault(rule["id"], {})
            rs.setdefault("actions", []).append(now)
            rs["actions"] = _recent(rs["actions"], now)
    return res, tickets


def _rule_line(rule: dict, do: str, res: dict) -> str:
    if do == "stop":
        names = ", ".join(res.get("names") or [])[:120]
        return f"Monitor stopped {res['stopped']} program(s) ({names}, {res.get('memory_gb', 0)} GB): rule '{rule['title']}'."
    what = words.ENTRY_WORDS.get(rule["then"].get("entry") or "", "orch folders")
    return f"Monitor removed {res['cleaned']} {what} ({res.get('freed_gb', 0)} GB): rule '{rule['title']}'. Never your own files."


def _act(
    root: Path, do: str, what: dict, things: list, table, helper_pids: set, st: dict, now: float, why: str
) -> tuple[dict, list[str]]:
    """The stop or the clean itself, the notice on each ticket. Returns (result, tickets told)."""
    if do == "stop":
        done = stop_programs(things, table, helper_pids, now)
        for d in done:
            if d.get("ok"):
                st["pending_stops"][f"{d['pid']}:{d['start']}"] = {
                    "pid": d["pid"],
                    "start": d["start"],
                    "name": d["name"],
                    "force_at": now + GRACE_S,
                }
        stopped = [d for d in done if d.get("ok")]
        if stopped:  # a try that stopped nothing uses no stop of the hour (ORCH-3825)
            st.setdefault("machine_stops", []).append(now)
            st["machine_stops"] = _recent(st.get("machine_stops", []), now)
        res = {
            "stopped": len(stopped),
            "names": sorted({d["name"] for d in stopped}),
            "memory_gb": round(sum(d.get("memory_gb") or 0 for d in stopped), 2),
            "pids": [d["pid"] for d in stopped][:50],
        }
        # the notice names what was stopped, not what was picked (ORCH-3825)
        tickets = sorted({m["ticket"] for m in things if m.get("ticket")})
        for t in tickets:
            mine = [d for d in stopped if d.get("ticket") == t]
            if not mine:
                continue
            n = len(mine)
            names = ", ".join(sorted({d["name"] for d in mine}))[:120]
            gb = round(sum(d.get("memory_gb") or 0 for d in mine), 2)  # this ticket's programs, not every ticket's
            notice(root, t, f"Monitor stopped {n} program(s) this ticket's helper started ({names}, {gb} GB): {why}.")
    else:
        results = catalogue.clean(what["entry"], things, root)
        res = {
            "cleaned": sum(1 for r in results if r["ok"]),
            "freed_gb": round(sum(r["freed_gb"] for r in results), 2),
            "refused": [r for r in results if not r["ok"]][:20],
        }
        tickets = []
    return res, tickets


def drop_proposal(st: dict, alert: dict | None, root: Path | None = None, why: str = "") -> None:
    """An alert's proposal goes with the alert: when it is replaced by a newer one or the rule clears. With `root`
    the drop is written to the audit log, with `why`."""
    if not (alert and alert.get("proposal")):
        return
    prop = st.get("proposals", {}).pop(alert["proposal"], None)
    if prop is not None and root is not None:
        store.audit(
            root,
            {
                "rule": prop.get("rule"),
                "target": prop.get("target"),
                "proposal": alert["proposal"],
                "do": "dropped",
                "why": why or "the rule is not firing any more",
            },
        )


def handle(root: Path, rule: dict, target: dict, event: str | None, ep: dict, st: dict, ctx, now: float) -> list:
    """Do what the rule says for this event. Returns audit-style records of what happened (also written)."""
    out: list[dict] = []
    if event is None:
        return out
    key = _alert_key(rule, target)
    do = rule["then"]["do"]
    rs = st["rules"].setdefault(rule["id"], {})
    value = target["values"].get(rule["when"]["metric"])
    starter = _starter(rule, target)
    alerts = st.setdefault("alerts", {})
    holds = st.setdefault("holds", {})

    if event == "clear":
        had_alert, had_hold = alerts.pop(key, None), holds.pop(key, None)  # both always go
        drop_proposal(st, had_alert, root)  # and the button that came with it (ORCH-3809)
        if had_alert is not None or had_hold is not None:
            out.append({"rule": rule["id"], "target": target["key"], "do": "clear", "value": value})
        ep.pop("told", None)
        ep.pop("offered", None)
        ep.pop("limit_counted", None)
        if not ep.get("hit_limit"):
            rs["limit_hits"] = 0  # an episode without a limit hit breaks the row
        ep.pop("hit_limit", None)
        ep.pop("tried_at", None)
        if ep.pop("acted_at", None) is not None:
            out.append({"rule": rule["id"], "target": target["key"], "do": "post-check", "value": value})
        return _write(root, out)

    if ep.get("acted_at") and event == "still" and not ep.get("post_done"):
        ep["post_done"] = True
        out.append({"rule": rule["id"], "target": target["key"], "do": "post-check", "value": value})

    if do in ("tell", "suggest", "hold_starts"):
        busy = None
        if rule["then"].get("offer") == "lower" and kind_of(rule["watch"]) == "computer":
            busy = None if lower.cannot() else targets.busiest(ctx, st)
            if busy is None:  # nothing to offer: that the computer is busy is told by the hold rule already
                return _write(root, out)
        speak = event == "fire" or (event == "still" and do != "hold_starts" and worse(rule, ep, value or 0))
        if do == "hold_starts":
            holds[key] = {
                "rule": rule["id"],
                "why": _words(rule, target, value),
                "since": holds.get(key, {}).get("since", now),
                "seen": now,  # confirmed by this look (cli.before_start ignores an unconfirmed hold)
            }
        if busy and not ep.get("offered"):  # nobody was busy enough when the rule fired: the first who is
            speak = ep["offered"] = True
        if not speak:
            return _write(root, out)
        text = f"{target['label']}: {said(rule['when']['metric'], value)}"
        if rule["when"]["metric"] == "file_events_gb":  # says what to do: only a restart ends it (ORCH-6815)
            text += ". Restart it when it suits you: that frees the memory."
        if busy:
            starter = starter or busy["ticket"]
            text = f"{', '.join(busy['names'])} use{'s' if len(busy['names']) == 1 else ''} {busy['cpu_pct'] / 100:.0f} cores."
        ep["spoke_value"] = value  # the next "worse" compares with this, not with the value at firing (ORCH-3809)
        alert = {
            "rule": rule["id"],
            "title": rule["title"],
            "target": target["key"],
            "label": target["label"],
            "do": do,
            "metric": rule["when"]["metric"],
            "value": value,
            "text": text,
            "since": alerts.get(key, {}).get("since", now),
            "ticket": starter,
            "phone": False,  # ORCH-4565: helpers that wait are Home-only news, never a phone message
            "computer": target.get("computer", "this"),
        }
        if do == "suggest":
            drop_proposal(
                st, alerts.get(key), root, "a newer suggestion replaced it"
            )  # one proposal per alert: the newer one replaces it
            prop = _proposal(st, rule, target, now, busy)
            if prop:
                alert["proposal"] = prop["id"]
                alert["verb"] = prop["verb"]
        alerts[key] = alert
        line = f"Monitor: {_words(rule, target, value)}."
        if alert.get("proposal"):
            line += f" Suggestion: orch monitor {alert['verb']} {alert['proposal']}"
        if starter:
            notice(root, starter, line)
        out.append(
            {
                "rule": rule["id"],
                "target": target["key"],
                "do": do,
                "value": value,
                "ticket": starter,
                **({"proposal": alert["proposal"]} if alert.get("proposal") else {}),
                **({"computer": target["computer"]} if target.get("computer") else {}),
            }
        )
        return _write(root, out)

    if do == "lower":
        return _write(root, out + _lower(root, rule, target, event, ep, rs, st, ctx, now, value))

    # stop / clean: one go, then a gap (act_gap) before the next go in the same episode. The cheap checks come
    # first: a try run, an off rule and a pause never look for candidates on a "still" look.
    if event == "still":
        if rule["state"] != "on" or paused(root):
            return _write(root, out)
        last = ep.get("tried_at") or ep.get("acted_at") or ep.get("fired_at")
        if isinstance(last, (int, float)) and 0 <= now - last < act_gap(rule):
            return _write(root, out)
    ep["tried_at"] = now
    if do == "stop":
        victims = would_stop(rule, target, st)
        what = _what_stop(victims)
    else:
        cands = catalogue.find(rule["then"]["entry"], root, now=now, cwds=_cwds(ctx))
        what = _what_clean(rule["then"]["entry"], cands)
    if not what["count"]:
        return _write(root, out)
    if rule["state"] == "trying":
        if event == "fire":
            from . import trycard

            trycard.count_try(rs, rule, now)  # the try-run card waits for 3 tries or a day
            rs["last_try"] = {"at": now, **what}
            out.append(
                {
                    "rule": rule["id"],
                    "target": target["key"],
                    "do": do,
                    "try": True,
                    "value": value,
                    "ticket": starter,
                    **what,
                }
            )
        return _write(root, out)
    if rule["state"] != "on":
        return _write(root, out)
    if paused(root):
        if event == "fire":
            out.append({"rule": rule["id"], "target": target["key"], "do": do, "skipped": "orch pause is on"})
        return _write(root, out)
    why = room(rule, rs, st, now, do == "stop")
    if why:
        ep["hit_limit"] = True
        went = note_limit(root, rule, rs, ep)
        out.append(
            {
                "rule": rule["id"],
                "target": target["key"],
                "do": do,
                "skipped": why,
                **({"rule_now": went} if went else {}),
            }
        )
        if went:
            alerts[key] = {
                "rule": rule["id"],
                "title": rule["title"],
                "target": target["key"],
                "label": target["label"],
                "do": "tell",
                "value": value,
                "since": now,
                "ticket": starter,
                "text": "This rule acted too often and went back to a try run. Look at it: "
                f"orch monitor rule show {rule['id']}",
            }
        return _write(root, out)
    done = carry_out(
        root,
        rule,
        st,
        do,
        what,
        victims if do == "stop" else cands,
        ctx.sample.procs,
        ctx.helper_pids,
        now,
        f"rule '{rule['title']}'",
        target["key"],
    )
    if done is None:
        out.append({"rule": rule["id"], "target": target["key"], "do": do, "skipped": "another action runs"})
        return _write(root, out)
    res, tickets = done
    ep["acted_at"] = now
    ep.pop("post_done", None)
    out.append(
        {
            "rule": rule["id"],
            "target": target["key"],
            "do": do,
            "value": value,
            "ticket": tickets[0] if tickets else (starter if do == "clean" else None),
            "allowed_by": rule.get("allowed_by"),
            **res,
        }
    )
    return _write(root, out)


def _lower(
    root: Path, rule: dict, target: dict, event: str, ep: dict, rs: dict, st: dict, ctx, now: float, value
) -> list:
    """A lower rule fires: every look lowers the matching programs that are not low yet. No limit an hour (nothing is
    lost, and a job started again and again is the case it is for); one line on the ticket per episode."""
    if lower.cannot():
        return []
    members = _may_lower(rule, target.get("members") or [])
    row = {"rule": rule["id"], "target": target["key"], "do": "lower", "value": value, "ticket": target.get("ticket")}
    if rule["state"] == "trying":
        if event != "fire" or not members:
            return []
        from . import trycard

        trycard.count_try(rs, rule, now)
        rs["last_try"] = {"at": now, **_what_stop(members)}
        return [{**row, "try": True, **_what_stop(members)}]
    if rule["state"] != "on" or paused(root):
        return []
    with store.action_lock(root) as got:
        done = (
            lower.apply(
                root, st, rule["id"], members, ctx.sample.procs, ctx.helper_pids, now, str(rule.get("allowed_by") or "")
            )
            if got
            else []
        )
    if not done:
        return []
    if not ep.get("told"):
        ep["told"] = True
        told_lower(root, done, f"rule '{rule['title']}'", rule.get("ticket"))
    return [{**row, **lower.what(done), "allowed_by": rule.get("allowed_by")}]


def told_lower(root: Path, done: list[dict], why: str, own: str | None = None) -> None:
    """One line on each ticket whose programs were slowed down; programs without a ticket: on the rule's ticket."""
    for t in sorted({d.get("ticket") or "" for d in done}):
        names = ", ".join(lower.what([d for d in done if (d.get("ticket") or "") == t])["names"])[:120]
        whose = "programs this ticket's helper started" if t else "programs no helper started"
        notice(root, t or own, f"Monitor slowed down {whose} ({names}): {why}. They go on running. "
                               f"Full speed again: orch monitor raise {t or 'other'}")  # fmt: skip


def _write(root: Path, rows: list[dict]) -> list[dict]:
    for r in rows:
        store.audit(root, r)
    return rows


# ---------------------------------------------------------------- a person's (or helper's) press


def run_proposal(root: Path, pid: str, by: str, st: dict, table, helper_pids: set, now: float) -> dict:
    """Carry out one proposal (`orch monitor stop|clean <id>`) with the same checks as a rule's own action: pause,
    the rule's actions an hour, the computer's stops an hour (`room`), then `carry_out`. The programs are checked
    again: still running, same start time, still not protected, and (unless the rule is wide) still with a launch
    record."""
    prop = st["proposals"].get(pid)
    if not prop:
        raise LookupError(
            f"There is no Monitor suggestion {pid} (it was carried out or is too old). See what is open: orch monitor"
        )
    if expired(prop, now):
        st["proposals"].pop(pid, None)
        raise LookupError(
            f"Monitor suggestion {pid} is older than 24 hours and was dropped: the numbers may have changed. "
            "See what is open now: orch monitor"
        )
    if paused(root):
        raise PermissionError(
            "Automation is paused here (orch pause); nothing is stopped or cleaned. Turn it back on with: orch resume"
        )
    rule = store.find_rule(root, prop["rule"])
    if rule is None:
        st["proposals"].pop(pid, None)
        raise LookupError(f"The rule behind Monitor suggestion {pid} is gone. See what is open: orch monitor")
    if prop["verb"] == "lower":
        with store.action_lock(root) as got:
            if not got:
                raise RuntimeError("Another Monitor action runs right now. Try again in a moment.")
            live = [m for m in prop["members"] if m.get("start") is not None and owned.still_same(m["pid"], m["start"])]
            done = lower.apply(root, st, rule["id"], live, table, helper_pids, now, by, click=True)
        if done:
            told_lower(root, done, f"as {by} asked")
        return _pressed(root, st, pid, prop, by, {"do": "lower", **lower.what(done)})
    stop = prop["verb"] == "stop"
    members = _may_stop(rule, prop["members"]) if stop else []
    if stop and prop["members"] and not members:
        raise PermissionError(
            "No helper started these programs, so Monitor does not stop them. "
            f"To let this rule stop any matching program: orch monitor rule wide {rule['id']}"
        )
    why = room(rule, st["rules"].setdefault(rule["id"], {}), st, now, stop)
    if why:
        raise RuntimeError(
            f"Monitor already acted as often as it may this hour ({why}); nothing was done. "
            "Try again later: orch monitor"
        )
    if stop:
        live = {(p.pid, owned.started_at(p, now)) for p in table}
        things = [
            m
            for m in members
            if any(
                m["pid"] == pp and st0 is not None and abs(st0 - (m["start"] or 0)) <= owned.START_SLACK_S
                for pp, st0 in live
            )
        ]
        what = _what_stop(things)
        text = f"as {by} asked"
    else:
        things = catalogue.find(prop["entry"], root, now=now, cwds=catalogue.process_dirs())
        what = _what_clean(prop["entry"], things)
        text = ""
    if things or not stop:
        done = carry_out(root, rule, st, prop["verb"], what, things, table, helper_pids, now, text, prop["target"])
        if done is None:
            raise RuntimeError("Another Monitor action runs right now. Try again in a moment.")
        res = {"do": prop["verb"], **done[0]}
    else:
        res = {"do": "stop", "stopped": 0, "names": [], "memory_gb": 0}
    return _pressed(root, st, pid, prop, by, res)


def _pressed(root: Path, st: dict, pid: str, prop: dict, by: str, res: dict) -> dict:
    """The suggestion was carried out: it and its alert go, and the audit log says who asked."""
    st["proposals"].pop(pid, None)
    for k, a in list(st.get("alerts", {}).items()):
        if a.get("proposal") == pid:
            st["alerts"].pop(k, None)
    _write(root, [{"rule": prop["rule"], "target": prop["target"], "proposal": pid, "by": by, **res}])
    return res
