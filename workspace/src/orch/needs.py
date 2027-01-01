"""`orch needs`: what waits for a person. One list for every surface (contracts/needs.schema.json).

Core rows come from tickets, runs and services alone: open questions, waits past their `until`, active
background add-ons that are not running, and work that stopped short (stuck.py: a pull request left open
after its checks passed, a helper idle at its prompt). An active add-on with `needs = true` adds rows through
`orch <name> needs --json`. The add-ons are asked side by side, while the core rows are made (ORCH-603):
an add-on with a saved answer gets FAST_BUDGET from the start, one without gets PULL_TIMEOUT. A late add-on
answers from its saved answer and one detached `orch needs --refresh-addon <name>` saves a fresh one for the
next call; saved rows come back with stale = true when the pull failed or the saved answer is older than
STALE_AFTER. An add-on that was late is not waited for the next time (ORCH-2289): its saved answer is shown
at once and the background refresh alone asks it, until one refresh gets its answer quickly again. An add-on
asked less than FRESH_FOR ago is not asked again while nothing it speaks of changed (ORCH-5741: every look
started one new process per add-on, most of them for the answer of a second before). So
`orch needs` takes about as long as its core part, however many add-ons are on.
A parked ticket (parked.py: in Backlog, or waiting on a time, a ticket or something outside) gives no row at
all, from the core or an add-on (ORCH-2431); `orch needs --parked` lists those.
The core names no add-on.
"""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import addons, diag, history, ownerpick, procs, readworker, services, ticketindex, tickets
from orch.errors import Refused

PULL_TIMEOUT = 2  # the longest an add-on is waited for: first answer, background refresh
FAST_BUDGET = 0.6  # seconds from the start of needs: a later add-on with a saved answer answers from it
FRESH_FOR = (
    10.0  # seconds an answer stands without asking again, while nothing it is about changed (_still_right)
)
STALE_AFTER = 120  # a saved answer older than this is shown as not up to date
TONES = ("needs-you", "bad", "warn")
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}:[A-Za-z0-9_.:-]{1,200}$")
KIND_RE = re.compile(r"^(question|overdue-wait|[a-z][a-z0-9-]{1,31}:[a-z][a-z0-9-]{1,31})$")
TIME_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
TID_RE = re.compile(r"^t_[a-z0-9]{6,16}$")
OPEN = ("done", "dropped")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clip(v: str, n: int) -> str:
    v = " ".join(str(v).split()) or "-"
    return v if len(v) <= n else v[: n - 1] + "…"


def _is_asked(text: str, qid: str) -> bool:
    """The line `orch ask` writes: "Asked qN, waiting", or "Asked qN" from a prepare run (ORCH-4155)."""
    return text == f"Asked {qid}" or text.startswith(f"Asked {qid},")


def _asked_at(root: Path, t: dict, qid: str) -> str:
    for h in history.lines(root, t):
        if isinstance(h, dict) and _is_asked(h.get("text", ""), qid) and h.get("at"):
            return h["at"]
    return t.get("updated_at") or t.get("created_at") or _now()


def _bring_back_row(tid: str, title: str, back: dict, now: str) -> dict:
    """The text comes from the fixed reason table by CODE (unknown code: the generic text); never the free
    `reason`/`at` of a record (the pending file is unsigned and agent-writable)."""
    from orch.worktrees import BRING_BACK_REASONS

    code = back.get("reason_code")
    reason = BRING_BACK_REASONS.get(
        code if isinstance(code, str) else "waiting", BRING_BACK_REASONS["waiting"]
    )
    return {
        "id": f"core:bring-back:{tid}",
        "source": "core",
        "kind": "copies:bring-back",
        "ticket": tid,
        # plain words (ORCH-2298, R7.1): where the work is, never a git word
        "title": _clip(f"The finished work from {title} is not in your project folder yet", 200),
        "text": "Bring it back into your project?",
        "reason": reason,
        "tone": "needs-you",
        "since": now,
        "cli": f"orch copy approve {tid}",
        "button": "Review and bring back",
    }


def _in_work(root: Path, tid: str) -> bool:
    """The ticket is there and not Done or dropped: it was opened again, so its work is not brought back now
    (only a Done ticket's is). The note that the work waits stays, for the next Done. A ticket that is gone
    or cannot be read is not "in work": its row stays."""
    try:
        return tickets.load(root, tid).get("status") not in OPEN
    except (Refused, OSError):
        return False


def _stopped(r: dict) -> bool:
    """A started ticket in To do with a task open: its helper may be gone with work left (ORCH-5709). One
    still Working has its helper's record and is read for that."""
    steps = r.get("steps") or {}
    return bool(
        r.get("started")
        and r.get("status") == "ready"
        and steps.get("total", 0) > steps.get("done", 0) + steps.get("wont", 0)
    )


def _may_need(r: dict, live: set[str]) -> bool:
    """True when the ticket of index row r could give a row below: a bring-back that waits, or an open ticket
    with an open question, a wait with an end time, a step that keeps failing (stuck.py), a ticket in Review
    (stuck.py), a started ticket back in To do with a task open (stuck.py) or a helper record (an idle
    helper, stuck.py). Every other ticket gives none, so its file is
    not read."""
    if r.get("bring_back"):
        return True
    if r.get("status") in OPEN:
        return False
    w = r.get("waiting_on") or {}
    return bool(
        r.get("questions_open")
        or r.get("failing")  # a step that keeps failing (stuck.py)
        or _stopped(r)  # its helper may be gone with tasks open (stuck.gone)
        or isinstance(w.get("until"), str)
        or isinstance(w.get("hold"), str)  # a start hold an add-on set (ORCH-4047)
        or w.get("kind") in ("ticket", "pr")  # it may be over and nothing started it (ORCH-4802, ORCH-5105)
        or r.get("status") == "review"
        or r["id"] in live
    )


def _candidates(root: Path, skip: set[str] | frozenset = frozenset(), only: str | None = None) -> list[dict]:
    """The tickets core_rows looks at, read in full, in list_all order: only those the index says may
    need a person (ORCH-521: with 10,000 tickets reading every file took seconds). skip: the parked ones.
    only: that ticket alone."""
    try:
        live = {
            e.name[:-5] for e in os.scandir(root / ".orch" / "run" / "tickets") if e.name.endswith(".json")
        }
    except OSError:
        live = set()
    out = []
    for r in ticketindex.rows(root):
        if r["id"] in skip or (only is not None and r["id"] != only) or not _may_need(r, live):
            continue
        try:
            t = tickets.load(root, r["id"])
        except (Refused, OSError):
            continue  # a listing never stalls on a bad file
        if not tickets.is_hidden(t):
            out.append(t)
    return out


def _hold_row(t: dict, title: str) -> list[dict]:
    """ORCH-4047: a ticket an add-on held from starting longer than a hold lasts (nothing lifted it: no
    `orch run tend` pass) is named, with the start that takes it on."""
    from orch import startask

    line = startask.stale_line(t)
    if not line:
        return []
    key = t.get("key") or t["id"]
    return [
        {
            "id": f"core:wait:{t['id']}",
            "source": "core",
            "kind": "overdue-wait",
            "ticket": t["id"],
            "title": title,
            "text": _clip(f"It {line}. Start it now: orch run start {key}", 500),
            "tone": "warn",
            "since": (t.get("waiting_on") or {}).get("at") or _now(),
            "cli": f"orch run start {key}",
        }
    ]


STRANDED_AFTER = 300  # seconds: what starts waiting tickets by itself looks about once a minute


def _stranded_row(root: Path, t: dict, title: str, now: str, by_hand) -> list[dict]:
    """ORCH-4802: a ticket that waits on another ticket or a pull request, that wait is over for
    STRANDED_AFTER and nothing started it (nothing here starts waiting tickets, or it is not running): it
    stayed Waiting for ever and no list named it. Nothing while paused or while the usage limit holds, when
    no start is meant to happen. by_hand() true: nothing here starts waiting tickets, so there is nothing to
    give time to and it is listed at once (ORCH-5105)."""
    waits = [w for w in tickets.active_waits(t) if w.get("kind") in ("ticket", "pr")]
    if not waits:
        return []
    from orch import brake, limitstop, runs, startwhen, tend

    if brake.paused(root) is not None or limitstop.active(root) is not None:
        return []
    if runs.snapshot(root, t["id"]).held:
        return []  # a helper is starting or running
    if any(i.get("via") == "slots" and not i.get("delivered_at") for i in runs._pending_read(root, t["id"])):
        return []  # one is in line for a free slot
    at = datetime.fromisoformat(now.replace("Z", "+00:00"))
    cutoff = (at - timedelta(seconds=STRANDED_AFTER)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for w in waits:
        hit = tend._wake_row(root, t, w)
        if hit is None:
            continue
        if w["kind"] == "pr":  # its state is kept on this ticket, so the ticket changed when it was learned
            since = t.get("updated_at")
            what = f"It waited for a pull request, which is {hit['other_status']} now"
        elif hit["action"] == "wake":
            since = (hit.get("o") or {}).get("updated_at") or w.get("at")
            word = startwhen.WORDS.get(hit["other_status"], "finished")
            what = f"It waited for {hit['other']}, which is {word} now"
        else:  # dropped, or not found: a watcher would ask the person
            since = w.get("at")
            word = "was dropped" if hit["why"] == "dropped" else "is not found"
            what = f"It waits for {hit['other']}, which {word}"
        since = since if isinstance(since, str) else now
        if by_hand():
            text = f"It can start now: {startwhen.over_words(hit)}."
        elif since > cutoff:
            continue  # just over; another wait may be over for longer (any one wakes the ticket)
        else:
            text = f"{what}, and no helper started. Continue starts it."
        return [
            {
                "id": f"core:wait:{t['id']}",
                "source": "core",
                "kind": "overdue-wait",
                "ticket": t["id"],
                "title": title,
                "text": _clip(text, 500),
                "tone": "warn",
                "since": since,
                "cli": f"orch run start {t.get('key') or t['id']}",
            }
        ]
    return []


def core_rows(root: Path, now: str | None = None, only: str | None = None) -> list[dict]:
    """orch's own rows, without the add-ons'. only: the rows of that ticket alone (see again)."""
    now = now or _now()
    rows = []
    from orch import parked

    resting = parked.ids(root, now)  # ORCH-2431: no row for these, whatever they hold
    seen = set(resting)

    @functools.cache  # reads every add-on's manifest: once, and only when a wait is over
    def by_hand() -> bool:
        from orch import startwhen, tend

        return not tend.wakes_running(root) and not startwhen.starts_waits(root)

    shown = history.shown_json(root, _candidates(root, resting, only))  # every person field as proven here
    for t in shown:
        seen.add(t["id"])
        back = (t.get("work") or {}).get("bring_back") or {}
        if back.get("state") == "waiting":
            rows.append(_bring_back_row(t["id"], t.get("title", t["id"]), back, now))
        if t.get("status") in OPEN or not isinstance(t.get("id"), str):
            continue
        title = _clip(t.get("title", t["id"]), 200)
        for q in t.get("questions") or []:
            if q.get("answer") is not None or tickets.asked_elsewhere(q):
                continue
            rows.append(
                {
                    "id": f"core:q:{t['id']}:{q['id']}",
                    "source": "core",
                    "kind": q.get("kind") or "question",
                    "ticket": t["id"],
                    "title": title,
                    "text": _clip(q.get("text", ""), 500),
                    "tone": "needs-you",
                    "since": _asked_at(root, t, q["id"]),
                    "answer": {
                        "question": q["id"],
                        "options": list(q.get("options") or []),
                        "labels": _option_labels(q),
                        "recommended": q.get("recommended"),
                        # ORCH-3400: the helper's reason, under the suggested answer
                        **(
                            {"because": q["because"]}
                            if q.get("recommended")
                            and isinstance(q.get("because"), str)
                            and q["because"].strip()
                            else {}
                        ),
                        "digest": tickets.question_digest(q),  # the question as shown: bound into the proof
                        # a draft is picked by a person on the review page; `orch answer` refuses it
                        **({"draft": True} if ownerpick.is_draft_card(q) else {}),
                    },
                }
            )
        w = t.get("waiting_on") or {}
        until = w.get("until")
        if isinstance(until, str) and until < now:
            if w.get("kind") == "time":
                text = "Wake time passed and no helper started. Continue starts it."
                cli = f"orch run start {t.get('key') or t['id']}"
            else:
                text = f"Waiting on {w.get('kind')} {w.get('ref', '')}".strip() + f", past {until}"
                cli = None
            row = {
                "id": f"core:wait:{t['id']}",
                "source": "core",
                "kind": "overdue-wait",
                "ticket": t["id"],
                "title": title,
                "text": _clip(text, 500),
                "tone": "warn",
                "since": until,
            }
            if cli:
                row["cli"] = cli
            rows.append(row)
        elif isinstance(w.get("hold"), str):
            rows += _hold_row(t, title)
        else:
            rows += _stranded_row(root, t, title, now, by_hand)
    from orch import worktrees

    for item in worktrees._pending(root)["kept"]:
        if only is not None and item["ticket"] != only:
            continue
        if item.get("bring_back") and item["ticket"] not in seen and not _in_work(root, item["ticket"]):
            rows.append(_bring_back_row(item["ticket"], item["ticket"], item, now))
    from orch import stuck

    halted = stuck.rows(root, shown)  # a pull request left open, a helper idle at its prompt
    # ORCH-2431, one row per ticket at most: a wait past its time gives way to the ticket's question or to
    # its row of work that stopped (ORCH-1205 showed "check failed" and "wake time passed" side by side)
    has_row = {r["ticket"] for r in [*rows, *halted] if r["kind"] != "overdue-wait"}
    rows = [r for r in rows if r["kind"] != "overdue-wait" or r["ticket"] not in has_row] + halted
    if only is not None:  # what follows is about the workspace, not about a ticket
        return rows
    rows += deploy_rows(root, now)
    rows += merge_rows(root, now)
    from orch import health

    health.soon(root)  # tool logins: a stale result is checked again in the background (ORCH-44)
    from orch import doctorpass

    doctorpass.soon(root)  # the machine's health checks, when set up here and due (ORCH-104)
    from orch import datalimits

    datalimits.soon(root)  # once a day: old run logs and other data of orch's own go (ORCH-5937)
    for r in services.workspace_rows(root):
        if not r["running"] and not r.get("idle"):
            # ORCH-2149: the add-on by the name a person reads (its dashboard label), never its package name
            shown = addons.display_title(r["name"])
            rows.append(
                {
                    "id": f"core:down:{r['name']}",
                    "source": "core",
                    "kind": "addon:not-running",
                    "ticket": None,
                    "title": shown,
                    "text": f"{shown} is not running (last seen {services.ago(r['last_seen'])})",
                    "tone": "bad",
                    "since": r["last_seen"] or now,
                    "cli": "orch start",
                }
            )
    from orch import ownpasses

    if row := ownpasses.need(root):  # ORCH-5821: a switch that came with the files
        rows.append(row)
    from orch import addonmoved

    rows += addonmoved.rows(root, now)  # an add-on that is part of another one now (ORCH-4795)
    return rows


DEPLOY_RED_H = 24  # a release deploy that waits longer than this is a red row (ORCH-4076)
KEEPER_STATE_MAX = 512 * 1024  # releasekeeper.STATE_ROOM: the keeper never writes more


def _utc(v) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00")) if isinstance(v, str) and v else None
    except ValueError:
        return None
    return d if d is None or d.tzinfo else d.replace(tzinfo=UTC)


def _keeper_state(root: Path) -> dict:
    """The release keeper's state file; {} when there is none or it cannot be read."""
    from orch import runs

    try:
        p = runs.run_dir(root) / "release-keeper.json"
        if p.stat().st_size > KEEPER_STATE_MAX:
            return {}
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return st if isinstance(st, dict) else {}


def _keeper_ticket(root: Path) -> str | None:
    """The id of the release keeper's role ticket, or None."""
    try:
        from orch import config

        role = (config.read(root).get("github") or {}).get("release_keeper")
        tid = tickets.resolve(root, role) if isinstance(role, str) and role.strip() else None
    except (Refused, OSError, ValueError):
        return None
    return tid if isinstance(tid, str) and TID_RE.match(tid) else None


def merge_rows(root: Path, now: str | None = None) -> list[dict]:
    """ORCH-5447: a green release whose Merge card orch ask refused (release.card_error in the keeper's state)
    as one row: a warning, red after DEPLOY_RED_H hours."""
    from orch.releasekeeper import PHASE_CHECKS

    rel = _keeper_state(root).get("release")
    if not isinstance(rel, dict) or rel.get("phase") != PHASE_CHECKS:
        return []
    n, why = rel.get("n"), rel.get("card_error")
    if not isinstance(n, (int, str)) or not re.fullmatch(r"\d+(\.\d+)?", str(n)) or not isinstance(why, str):
        return []
    at = _utc(now or _now()) or datetime.now(UTC)
    since = _utc(rel.get("card_at")) or at
    url = rel.get("url")
    text = f"Release {n} is green, but its Merge card was not saved ({_clip(why, 200).rstrip('.')}). "
    text += "The release keeper tries again every pass"
    text += f"; or merge it yourself: {url}" if isinstance(url, str) and url.startswith("https://") else "."
    return [
        {
            "id": f"core:merge:{n}",
            "source": "core",
            "kind": "release:merge",
            "ticket": _keeper_ticket(root),
            "title": f"Release {n} has no Merge card",
            "text": _clip(text, 500),
            "tone": "bad" if (at - since).total_seconds() >= DEPLOY_RED_H * 3600 else "warn",
            "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    ]


def deploy_rows(root: Path, now: str | None = None) -> list[dict]:
    """ORCH-4076: the release keeper's deploy that waits (its state, `.orch/run/release-keeper.json`), as one
    row: while its deploy card could not be saved (the refusal and the next try), and once it waited
    DEPLOY_RED_H hours with the card unanswered. Red after DEPLOY_RED_H hours, else a warning. The deploy card
    of release 80 was refused for three days and nothing said so. Only the state file is read (no add-on, no
    GitHub); a workspace without the keeper has no file and gets no row."""
    dep = _keeper_state(root).get("deploy")
    if not isinstance(dep, dict) or not isinstance(dep.get("n"), int) or not isinstance(dep.get("what"), str):
        return []
    at = _utc(now or _now()) or datetime.now(UTC)
    since = _utc(dep.get("at")) or _utc(dep.get("ask_at")) or at
    late = (at - since).total_seconds() >= DEPLOY_RED_H * 3600
    saved = isinstance(dep.get("qid"), str) and bool(dep["qid"])
    by, asked, unsent = dep.get("by"), _utc(dep.get("asked")), dep.get("send_error")
    if asked:  # handed to another workspace: its own day to install, then red (ORCH-6977)
        since, late = asked, (at - asked).total_seconds() >= DEPLOY_RED_H * 3600
    if saved and not late and not unsent:
        return []  # the deploy card itself is the row (a question of the role ticket)
    n, what = dep["n"], _clip(dep["what"], 60)
    host, err, nxt = dep.get("host"), dep.get("ask_error"), _utc(dep.get("ask_next"))
    if by and asked:
        text = (
            f"Release {n}: {_clip(str(by), 40)} was asked {since:%d %b %H:%M} UTC to install the {what} "
            "server; it does not answer with this release yet."
        )
    elif by and unsent:
        text = (
            f"Release {n} changed the {what} server; the request to {_clip(str(by), 40)} was not sent "
            f"({_clip(str(unsent), 200)}). The release keeper tries again."
        )
    elif saved:
        text = (
            f"Release {n} changed the {what} server and waits since {since:%d %b %H:%M} UTC: "
            "answer its deploy card."
        )
    elif isinstance(host, str) and host:
        text = f"Release {n} changed the {what} server; no deploy card yet: {host}"
    else:
        text = f"Release {n} changed the {what} server; its deploy card was not saved"
        why = str(err or "").removeprefix("The deploy question was not saved").strip(" :;.")
        text += f" ({why})" if why else ""
        text += (
            f". The release keeper tries again at {nxt:%H:%M} UTC."
            if nxt
            else ". The release keeper tries again."
        )
    return [
        {
            "id": f"core:deploy:{n}",
            "source": "core",
            "kind": "release:deploy",
            "ticket": _keeper_ticket(root),
            "title": f"Release {n} is not deployed",
            "text": _clip(text, 500),
            "tone": "bad" if late else "warn",
            "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    ]


# ---------------------------------------------------------------- add-on rows


def _cache_path(root: Path, name: str) -> Path:
    return root / ".orch" / "run" / "needs-cache" / f"{name}.json"


def _valid_row(name: str, r: object) -> dict | None:
    """A row from an add-on: the right shape, its own source, ids under its own name. Else dropped."""
    if not isinstance(r, dict):
        return None
    try:
        ok = (
            r["source"] == name
            and isinstance(r["id"], str)
            and ID_RE.match(r["id"])
            and r["id"].startswith(name + ":")
            and isinstance(r["kind"], str)
            and KIND_RE.match(r["kind"])
            and (r["ticket"] is None or (isinstance(r["ticket"], str) and TID_RE.match(r["ticket"])))
            and isinstance(r["title"], str)
            and 0 < len(r["title"]) <= 200
            and isinstance(r["text"], str)
            and 0 < len(r["text"]) <= 500
            and r["tone"] in TONES
            and isinstance(r["since"], str)
            and TIME_RE.match(r["since"])
        )
    except KeyError:
        return None
    if not ok:
        return None
    out = {k: v for k, v in r.items() if k != "stale"}
    out["stale"] = False
    return out


def _read_cache(root: Path, name: str) -> list[dict] | None:
    try:
        data = json.loads(_cache_path(root, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    return [r for r in (_valid_row(name, x) for x in data) if r]


def _write_cache(root: Path, name: str, rows: list[dict]) -> None:
    p = _cache_path(root, name)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        procs.write_text_atomic(p, json.dumps(rows))
    except OSError:
        pass


def _asked_mark(root: Path, name: str) -> Path:
    """Beside a good saved answer: when the add-on was asked for it (the text) and when it had answered (the
    file's own time)."""
    return _cache_path(root, name).with_suffix(".asked")


def _again_mark(root: Path, name: str) -> Path:
    """When one of the add-on's commands last ran: an answer asked before that is out of date."""
    return _cache_path(root, name).with_suffix(".again")


def _outdated(root: Path, name: str) -> bool:
    """One of the add-on's commands ran and no answer asked after it has been saved yet."""
    return _again_mark(root, name).is_file() and not _asked_mark(root, name).is_file()


def _save_answer(root: Path, name: str, rows: list[dict], asked: float) -> None:
    try:
        if asked <= float(_again_mark(root, name).read_text(encoding="utf-8")):
            return  # asked before a command of the add-on (`Got it`) and answered after it (ORCH-6475)
    except (OSError, ValueError):
        pass
    _write_cache(root, name, rows)
    try:
        procs.write_text_atomic(_asked_mark(root, name), repr(asked))
    except OSError:
        pass  # only the speed: it is asked again


def ask_again(root: Path, name: str) -> None:
    """The next needs asks this add-on, however short ago it answered (one of its commands ran)."""
    try:
        _asked_mark(root, name).unlink(missing_ok=True)
        _again_mark(root, name).parent.mkdir(parents=True, exist_ok=True)
        procs.write_text_atomic(_again_mark(root, name), repr(time.time()))
    except OSError:
        pass


OWN_FILES_MAX = 2000  # more files than this in an add-on's own folder are not looked through: it is asked


def _own_files_changed(root: Path, name: str, since_ns: int) -> bool:
    """Something in the add-on's own folder (.orch/addons/<name>, two levels) was written since `since_ns`."""
    folders, seen = [(root / ".orch" / "addons" / name, 0)], 0
    while folders:
        d, depth = folders.pop()
        try:
            if d.stat().st_mtime_ns >= since_ns:
                return True
            entries = list(os.scandir(d))
        except FileNotFoundError:
            continue  # it keeps nothing here
        except OSError:
            return True
        seen += len(entries)
        if seen > OWN_FILES_MAX:
            return True
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < 1:
                        folders.append((Path(e.path), depth + 1))
                elif e.stat(follow_symlinks=False).st_mtime_ns >= since_ns:
                    return True
            except OSError:
                return True
    return False


def _still_right(root: Path, name: str) -> list[dict] | None:
    """The add-on's saved rows when it was asked less than FRESH_FOR ago and, since then, nothing changed that
    they are about: its own files, the tickets with its data and the tickets its rows name. None: ask it."""
    mark = _asked_mark(root, name)
    try:
        answered = mark.stat().st_mtime_ns
        if not 0 <= time.time() - answered / 1e9 < FRESH_FOR:
            return None
        asked = float(mark.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = _read_cache(root, name)
    if rows is None or _own_files_changed(root, name, answered):
        return None
    named = {r["ticket"] for r in rows if r["ticket"]}
    # a hundredth earlier: a file's time comes from a coarser clock than time.time()
    if ticketindex.changed_since(root, asked - 0.01, lambda r: r["id"] in named or name in r["ext"]):
        return None
    return rows


# Set for an add-on's `needs --json` child: an `orch needs` under it asks no add-on again (ORCH-2372).
INSIDE = "ORCH_NEEDS_INSIDE"


def _argv(m: dict) -> list[str]:
    """The add-on's own `needs --json`. One built into orch (run = "orch") is `orch <name> needs --json`:
    without its name this was plain `orch needs --json`, which asked the same add-on again, and so on without
    end, each in its own process group, so stopping the first never stopped the rest (ORCH-2372)."""
    own = [str(m["name"])] if m["run"] == "orch" and m.get("name") else []
    return [sys.executable, "-P", "-m", m["run"], *own, "needs", "--json"]


def _parse(name: str, out: str) -> list[dict] | None:
    if len(out) > 256 * 1024:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    return [x for x in (_valid_row(name, y) for y in data) if x]


_OWN_SLOT = Path()  # marks: no slot of its own, the process already holds one (the background refresh)


class _Pull(threading.Thread):
    """One add-on's `needs --json` in its own child, read by a daemon thread, so all add-ons and the core
    rows are made at the same time. `rows` is None until a good answer came; `stop()` ends a late child."""

    def __init__(self, root: Path, name: str, m: dict):
        super().__init__(daemon=True, name=f"needs-{name}")
        self.root, self.name_, self.m = root, name, m
        self.rows: list[dict] | None = None
        self.asked = time.time()
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._stopped = False

    def _slot(self) -> Path | None:
        """A slot of the workspace's background budget for this child (ORCH-2407), waited for until one is
        free or this pull is stopped (its caller then answers from the saved rows). None: not started."""
        if procs.bg_depth() >= 2:  # the child of background work never starts one more
            return None
        if procs.bg_depth() == 1:  # the background refresh: its one child runs in the refresh's own slot
            return _OWN_SLOT
        end = time.monotonic() + PULL_TIMEOUT
        while True:
            slot = procs.bg_claim(self.root, "ask")
            if slot is not None or self._stopped or time.monotonic() > end:
                return slot
            time.sleep(0.05)

    def run(self) -> None:
        slot = self._slot()
        if slot is None:
            return
        try:
            self._run(slot)
        finally:
            if slot is not _OWN_SLOT:
                procs.bg_release(slot, self.proc.pid if self.proc is not None else None)

    def _run(self, slot: Path) -> None:
        env = {
            **os.environ,
            procs.BG_DEPTH: str(procs.bg_depth() + 1),
            "ORCH_ADDON": self.name_,
            INSIDE: "1",
            "ORCH_ROOT": str(self.root),
            "ORCH_BIN": addons.orch_bin(),
            "PYTHONIOENCODING": "utf-8",  # read as UTF-8 below, whatever the system's code page
            procs.DEADLINE: str(PULL_TIMEOUT + 8),  # ends itself if this caller dies first (ORCH-2927)
        }
        own_group = (
            {"creationflags": 0x00000200}  # CREATE_NEW_PROCESS_GROUP: stopped as a tree (taskkill /T)
            if os.name == "nt"
            else {"start_new_session": True}  # its own process group: stopped with what it started
        )
        try:
            with self._lock:
                if self._stopped:
                    return
                self.proc = subprocess.Popen(
                    _argv(self.m),
                    cwd=self.root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **own_group,
                )
                procs.die_with_me(self.proc)  # Windows: ends with this process, whatever kills it
                if slot is not _OWN_SLOT:
                    procs.bg_bind(slot, self.proc.pid)
            out, _ = self.proc.communicate(timeout=PULL_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.stop()
            return
        except (subprocess.SubprocessError, OSError, ValueError):
            return
        if self.proc.returncode == 0:
            self.rows = _parse(self.name_, out)

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            p = self.proc
        if p is not None and p.poll() is None:
            _kill_tree(p)


def _kill_tree(p: subprocess.Popen) -> None:
    """Stop a late add-on and what it started (Factory runs `orch ticket list`): its own process group on
    POSIX, taskkill /T on Windows. Only the child this process started; never raises."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(p.pid), "/T", "/F"],
                capture_output=True,
                timeout=5,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
        else:
            import signal

            os.killpg(p.pid, signal.SIGKILL)  # start_new_session: the group id is the child's pid
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        p.kill()
        p.wait(timeout=1)
    except (OSError, subprocess.SubprocessError):
        pass


def _pull(root: Path, name: str, m: dict) -> list[dict] | None:
    """One add-on's rows, waited for up to PULL_TIMEOUT (the background refresh)."""
    p = _Pull(root, name, m)
    p.start()
    p.join(PULL_TIMEOUT + 1)
    if p.is_alive():
        p.stop()
        return None
    return p.rows


def _late_mark(root: Path, name: str) -> Path:
    """Left when this add-on answered later than FAST_BUDGET: the next needs does not wait for it again."""
    return _cache_path(root, name).with_suffix(".late")


def _set_late(root: Path, name: str, late: bool) -> None:
    try:
        if late:
            _late_mark(root, name).touch()
        else:
            _late_mark(root, name).unlink(missing_ok=True)
    except OSError:
        pass  # only the speed: the add-on is waited for FAST_BUDGET again


def _refresh_mark(root: Path, name: str) -> Path:
    return _cache_path(root, name).with_suffix(".refreshing")


def _spawn_refresh(root: Path, name: str) -> bool:
    """Start one detached `orch needs --refresh-addon <name>` that saves a fresh answer (inside a warm worker,
    which lives on: a thread instead of a new orch process, ORCH-4725), at most one per add-on at a time (the
    mark is made atomically; one older than PULL_TIMEOUT + 3 s was left behind and is
    taken over). Never raises, never waits."""
    try:
        if os.environ.get("ORCH_NO_NEEDS_REFRESH"):
            return False
        mark = _refresh_mark(root, name)
        mark.parent.mkdir(parents=True, exist_ok=True)
        try:
            if time.time() - mark.stat().st_mtime >= PULL_TIMEOUT + 3:
                mark.unlink()  # left by a refresh that never finished
        except OSError:
            pass
        if procs.bg_depth() >= 1:  # inside background work (ORCH-2407): no mark, no start
            return False
        try:
            os.close(os.open(mark, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))  # one caller wins
        except FileExistsError:
            return False
        if readworker.IN_WORKER:  # it asks the add-on in a slot of the asked add-ons, as the process did
            threading.Thread(
                target=refresh, args=(root, name), daemon=True, name=f"needs-refresh-{name}"
            ).start()
            return True
        started = procs.background_start(
            root,
            procs.orch_python_argv("needs", "--refresh-addon", name),
            light=True,
            cwd=Path(os.path.realpath(tempfile.gettempdir())),
            env={**os.environ, "ORCH_ROOT": str(root)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **procs.background_popen_kwargs(),
        )
        if not started:  # the pool of asked add-ons is used up: a later needs starts it
            mark.unlink(missing_ok=True)
            return False
        return True
    except Exception:  # noqa: BLE001  a refresh that cannot start never holds up needs
        return False


def refresh(root: Path, name: str) -> bool:
    """`orch needs --refresh-addon <name>`: ask that add-on once and save a good answer. True when saved."""
    try:
        m = addons.active_manifests(root).get(name)
        if not m or not m.get("needs"):
            return False
        began, asked = time.monotonic(), time.time()
        rows = _pull(root, name, m)
        # asked in line again once it answers well inside the budget (half: there the core rows are made
        # at the same time); no good answer: the next needs asks it itself and says what is wrong
        if rows is None or time.monotonic() - began < FAST_BUDGET / 2:
            _set_late(root, name, False)
        if rows is None:
            return False
        _save_answer(root, name, rows, asked)
        return True
    finally:
        try:
            _refresh_mark(root, name).unlink()
        except OSError:
            pass


def _cache_age(root: Path, name: str) -> float | None:
    try:
        return time.time() - _cache_path(root, name).stat().st_mtime
    except OSError:
        return None


def _unavailable(name: str) -> list[dict]:
    return [
        {
            "id": f"{name}:needs-unavailable",
            "source": name,
            "kind": f"{name}:needs",
            "ticket": None,
            "title": name,
            "text": f"{name} did not answer, so what it needs from you may be missing.",
            "tone": "warn",
            "since": _now(),
            "stale": True,
        }
    ]


def _settle(root: Path, name: str, p: _Pull, deadline: float | None) -> list[dict]:
    """The rows of one started pull: its answer when it came by the deadline (saved for next time), else the
    saved answer (a late one starts a background refresh), else one warn row."""
    if deadline is not None:
        p.join(max(0.0, deadline - time.monotonic()))
    late = p.is_alive()
    if late:
        p.stop()
    elif p.rows is not None:
        _save_answer(root, name, p.rows, p.asked)
        return p.rows
    cached = _read_cache(root, name)
    if cached is None:
        return _unavailable(name)
    if late:
        _set_late(root, name, True)
        return _saved(root, name, cached)
    return [{**r, "stale": True} for r in cached]  # the add-on answered, but not with good rows


def _saved(root: Path, name: str, cached: list[dict]) -> list[dict]:
    """A late add-on's saved rows (not up to date once older than STALE_AFTER); one background refresh
    saves a fresh answer for the next call."""
    _spawn_refresh(root, name)
    age = _cache_age(root, name)
    stale = age is None or age > STALE_AFTER
    return [{**r, "stale": stale} for r in cached]


def addon_rows(root: Path, name: str, m: dict) -> list[dict]:
    """One add-on's rows on their own (waits up to PULL_TIMEOUT)."""
    p = _Pull(root, name, m)
    p.start()
    return _settle(root, name, p, time.monotonic() + PULL_TIMEOUT + 1)


def _option_labels(q: dict) -> list[str]:
    """One short line per option: "A Title" when a card option has its own title."""
    card = q.get("card") if isinstance(q.get("card"), dict) else {}  # a hand-edited card may be text
    pv = card.get("preview") if isinstance(card.get("preview"), dict) else {}
    titles = {o.get("id"): o.get("title") for o in pv.get("options") or [] if isinstance(o, dict)}
    out = []
    for o in q.get("options") or []:
        t = titles.get(o)
        out.append(f"{o} {_clip(t, 40)}" if t and t != o else str(o))
    return out


def needs(root: Path) -> list[dict]:
    with ticketindex.reuse():  # one read-only pass: the ticket files are looked at once
        return _needs(root)


def _needs(root: Path) -> list[dict]:
    start = time.monotonic()
    pulls: dict[str, _Pull | list[dict]] = {}
    right: set[str] = set()  # answered a moment ago and nothing changed: neither asked nor refreshed
    # asked by an add-on's own needs command: the core rows only, never the add-ons once more
    asked = {} if os.environ.get(INSIDE) else addons.active_manifests(root)
    for name, m in sorted(asked.items()):
        if m.get("needs"):
            if (fresh := _still_right(root, name)) is not None:
                pulls[name] = fresh
                right.add(name)
                continue
            # late last time: its saved answer now, never a wait for (and a stop of) a child that comes late
            late = _late_mark(root, name).is_file() and not _outdated(root, name)
            saved = _read_cache(root, name) if late else None
            if saved is not None:
                pulls[name] = saved  # its refresh starts after the core rows, not beside them
                continue
            pulls[name] = _Pull(root, name, m)
            pulls[name].start()  # side by side, while the core rows are made
    try:
        with diag.span(
            "needs.core_rows", root=root, min_ms=diag.SLOW_MS
        ):  # ORCH-2928: where a slow needs waits
            core = core_rows(root)
    except BaseException:
        for p in pulls.values():
            if isinstance(p, _Pull):
                p.stop()
        raise
    seen = {r["id"] for r in core}
    from orch import parked

    resting: set[str] | None = None  # read only when an add-on names a ticket (not once per caller)
    answered = {(r["ticket"], r["answer"]["question"]) for r in core if "answer" in r}
    rows = list(core)
    for name, p in pulls.items():
        # waited for in full without a saved answer, and when a command of its own has outdated it
        usable = _cache_path(root, name).is_file() and not _outdated(root, name)
        budget = FAST_BUDGET if usable else PULL_TIMEOUT + 1
        with diag.span("needs.addon", root=root, min_ms=diag.SLOW_MS, addon=name, saved=isinstance(p, list)):
            got = (
                p
                if name in right
                else _saved(root, name, p)
                if isinstance(p, list)
                else _settle(root, name, p, start + budget)
            )
        for r in got:
            if r["ticket"] is not None:
                if resting is None:
                    resting = parked.ids(root)
                if r["ticket"] in resting:
                    continue  # ORCH-2431: an add-on's row on a parked ticket waits with it
            ans = r.get("answer")
            same_q = isinstance(ans, dict) and (r["ticket"], ans.get("question")) in answered
            if r["id"] in seen or same_q:
                continue
            seen.add(r["id"])
            rows.append(r)
    return _sorted(rows)


def _sorted(rows: list[dict]) -> list[dict]:
    order = {t: i for i, t in enumerate(TONES)}
    return sorted(rows, key=lambda r: (order.get(r.get("tone"), len(order)), r.get("since") or "", r["id"]))


def again(root: Path, held: list[dict], tid: str) -> list[dict]:
    """`held` (an earlier needs()) with orch's own rows of ticket `tid` read again (ORCH-5740: a click on one
    ticket read every ticket and asked every add-on). An add-on's rows stay as they were, minus those of a
    ticket that is parked now and those that ask what a row of orch's asks already; `held` is not changed."""
    from orch import parked

    own = core_rows(root, only=tid)
    resting = tid in parked.ids(root)
    asked = {r["answer"]["question"] for r in own if "answer" in r}

    def stays(r: dict) -> bool:
        if r.get("ticket") != tid:
            return True
        ans = r.get("answer")
        return (
            r.get("source") != "core"
            and not resting
            and not (isinstance(ans, dict) and ans.get("question") in asked)
        )

    return _sorted([r for r in held if stays(r)] + own)
