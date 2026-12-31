"""`orch pull-requests view`: the Pull requests page (orch.addon-view/1). Read only, from prs.json: no GitHub call."""

from __future__ import annotations

import re
import statistics
import time
from datetime import UTC, datetime, timedelta, tzinfo

from . import poll, service, settings, store
from . import prread as gh
from .picture import CHECKED, DEFAULT_WHY, NO_RUNNER, STOPPED, STOPPED_PAGE, paused_words, picture
from .runner import pr_key

# D5: the notice when GitHub is not set up or not signed in (no command, nothing about "this computer")
NOT_CONNECTED = "GitHub is not connected yet. Ask a helper in Chat to connect it. This page fills in within a minute after that."
EMPTY_TEXT = "Add a pull request link to a ticket and it shows up here with its checks."
NOT_CONNECTED_EMPTY = (
    "Once GitHub is connected, pull requests linked from tickets show up here with their checks."
)
# ORCH-3736 (B2): the not-connected page's one filled button starts the connection: Chat, where a helper connects it
ASK_HELPER = {"label": "Ask in Chat", "to": "app:chat"}

# ORCH-6915: a stopped merge queue starts with one click. An act needs a target; this one stands for the queue
START_AGAIN = {
    "label": "Start it again",
    "action": {"op": "addon.act", "args": {"verb": "start-queue", "target": "q_runner"}},
}

MOST_ROWS = 100
MERGE_TEXT = {
    "ready": "Ready to merge",
    "blocked": "Blocked",
    "behind": "Behind its base",
    "conflict": "Has a conflict",
    "draft": "Draft",
    "unknown": "Not known yet",
    "merged": "Merged",
    "closed": "Closed",
}
PR_LINK = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)")
# order on the page: what needs someone first, then the merge queue in its order, then the rest
NEEDS, CHECKING, IN_LINE, OTHER, READY, DRAFT = range(6)

COLUMNS = [
    {"key": "num", "label": "#", "type": "text"},
    {"key": "pr", "label": "Pull request", "type": "text"},
    {"key": "why", "label": "What is going on", "type": "text"},
    {"key": "ticket", "label": "Ticket", "type": "text"},
    {"key": "state", "label": "State", "type": "text"},
    {"key": "in_line", "label": "In line for", "type": "duration"},
]
FOLD = 15  # rows shown under All before "Show N more"
DAYS = 14  # the charts' span
CHIPS = 30  # pull requests shown in one stage of a merge queue
RECENT_GROUPS = 12  # the bars under "Merged lately"
# the State column is the tab: one word per kind, its colour; the detail sits in "What is going on"
SENT_BACK = "Sent back"  # out of the merge queue by the queue itself, and somebody must repair it (ORCH-6599)
TONE = {SENT_BACK: "bad", "Checks failed": "bad", "Has a conflict": "warn", "Ready to merge": "good"}


def _key(url) -> str:
    """One spelling per pull request: a row from a ticket's link keeps GitHub's capitals (Acme/App), the merge
    queue keeps lower case. Compared by address, a queued pull request of such a repository showed twice, once
    as "Not in the merge queue"."""
    return pr_key(str(url or "")) or str(url or "")


def _clean(text: str) -> str:
    """One line for the page: no angle brackets, a pull request by its number, never a raw address."""
    text = " ".join(str(text or "").replace("<", "").replace(">", "").split())
    return PR_LINK.sub(lambda m: f"#{m[1]}", text)


def _cut(text: str, limit: int) -> str:
    """The text up to `limit` characters, cut at a whole word and ended with '…' (never in the middle of a word)."""
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    if text[limit - 1] != " " and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ;,:(-") + "…"


def _since(stamp, now: float) -> int | None:
    try:
        t = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None
    secs = max(0, int(now - t))
    return secs if secs < 60 else secs // 60 * 60  # whole minutes: the seconds only add noise


def minutes(secs: int | None) -> str:
    """A wait in words, as the dashboard writes a duration cell: '12 min', '2 h 10 min'."""
    if secs is None:
        return ""
    if secs < 60:
        return "less than a minute"
    m = secs // 60
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


def _nth(n: int) -> str:
    end = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{end} in line"


def _plain_why(why: str) -> str:
    """The queue's own reason, without its default words (the place says those) and its 'waits again:'."""
    why = _clean(why)
    if why.lower() in DEFAULT_WHY or why.lower().startswith("in the group #"):
        return ""
    why = why.removeprefix("waits again: ").removeprefix("Waits again: ")
    return why[:1].upper() + why[1:] if why else ""


def repair_note(tk: dict | None, runs: dict[str, str] | None) -> str:
    """Whether a helper is on the linked ticket of a red pull request, read from `orch run list` (`runs`; None when
    it could not be read). An open ticket is not a helper waiting for it, and a helper on the ticket may be busy with
    other work, so the words never say it is fixing the check. The ticket is named, so it stays with the check."""
    if not tk:
        return "No ticket is linked: make a ticket for it so a helper can fix it."
    key = _clean(tk.get("key") or tk["id"])[:40]
    if runs is None:
        return f"Helper status on {key} could not be checked; tries again by itself."
    if tk["id"] in runs:
        return f"A helper is running on {key}, maybe not on this check."
    return f"No helper running on {key}. Open the ticket to fix it."


RED_NAMES = re.compile(r"^Checks of #\d+ failed(?: again after one rerun)?: ([^.;]+)")


def back_reason(entry: dict) -> str:
    """Why the merge queue sent it back, in one short sentence; the ticket's history has the queue's full words."""
    why = _clean(entry.get("why"))
    if entry.get("red_head"):
        names = RED_NAMES.match(why)
        return f"Its checks were red: {names[1].strip()}." if names else "Its checks were red."
    if entry.get("back_for") == "conflict":
        return f"It has a conflict with {_clean(entry.get('base')) or 'its base branch'}."
    return why if why.endswith(".") else f"{why}."


def back_note(entry: dict, tk: dict | None, runs: dict[str, str] | None) -> str:
    """The reason and what to do; a helper on its ticket, or no ticket at all, is said instead of "Repair it."."""
    idle = bool(tk) and runs is not None and tk["id"] not in runs
    return f"{back_reason(entry)} {'Repair it.' if idle else repair_note(tk, runs)}"


def _runs(root) -> dict[str, str] | None:
    """{ticket id: helper name} of every live helper run; None when orch cannot list them (not known, not "none")."""
    got = poll.orch(root, "run", "list")
    rows = got.get("runs") if isinstance(got, dict) else None
    if not isinstance(rows, list):
        return None
    return {
        r["ticket"]: str(r.get("agent") or "")
        for r in rows
        if isinstance(r, dict) and isinstance(r.get("ticket"), str) and r.get("state") == "alive"
    }


def _failed_what(checks: dict) -> str:
    """The failed checks as one sentence: 'lint failed.', '2 checks failed: lint and light.' (a bare 'lint, light
    failed.' read like one name, report r-1127-0539-ws-3)."""
    names = [_clean(n) for n in (checks.get("failed_names") or []) if _clean(n)]
    if not names:
        return "A check failed."
    failed = checks.get("failed") if isinstance(checks.get("failed"), int) else 0
    count = max(len(names), failed) if len(names) >= 5 else len(names)  # failed_names keeps at most 5
    if count == 1:
        return f"{names[0]} failed."
    shown = " and ".join(names) if count == 2 else ", ".join(names[:2]) + f" and {count - 2} more"
    return f"{count} checks failed: {shown}."


def _pr_state(r: dict, repair: str = "", has_ticket: bool = True) -> tuple[int, str, str]:
    """(order, state, note) of an open pull request that is not in the merge queue."""
    status, merge, checks = r.get("status"), r.get("merge"), r.get("checks") or {}
    if status == "draft" or merge == "draft":
        return DRAFT, "Draft", "Not checked while it is a draft."
    if status == "checks failed":
        what = _failed_what(checks)  # the check first: the State column says the rest
        return NEEDS, "Checks failed", f"{what} {repair or 'Open the ticket to fix it.'}"
    if status == "conflict" or merge == "conflict":
        if not has_ticket:
            return (
                NEEDS,
                "Has a conflict",
                "No ticket is linked: make a ticket for it so a helper can sort out the conflict.",
            )
        return NEEDS, "Has a conflict", "Open the ticket to sort out the conflict."
    if status == "checks running":
        left = checks.get("running")
        return OTHER, "Checks running", f"{left} check{'' if left == 1 else 's'} left." if left else ""
    if status == "ready to merge":
        return READY, "Ready to merge", "Not in the merge queue."
    return OTHER, MERGE_TEXT.get(merge, "Not known yet"), ""


def _tickets(root, data: dict, qrows: list[dict]) -> tuple[dict, dict, dict]:
    """(owner, ids, keys): {pull request url: {"id", "key"}} of the linked tickets, {id or key: id} and {id: key}
    for the tickets the merge queue names. From the job's last pass (prs.json "linked") when it covers every
    ticket the queue names; else every ticket is read as before (an older prs.json, a queue row of a ticket that
    links nothing kept). Reading all tickets in full took 7 to 12 s at 2,600 tickets on a busy machine, longer
    than the dashboard waits for the page (ORCH-2529)."""
    linked = data.get("linked")
    if isinstance(linked, dict):
        owner = {
            u: {"id": t["id"], "key": str(t.get("key") or t["id"])}
            for u, t in linked.items()
            if isinstance(u, str) and isinstance(t, dict) and isinstance(t.get("id"), str)
        }
        ids = {t["id"]: t["id"] for t in owner.values()} | {t["key"]: t["id"] for t in owner.values()}
        if all(str(q.get("ticket") or "") in ids for q in qrows if q.get("ticket")):
            return owner, ids, {t["id"]: t["key"] for t in owner.values()}
    ts = poll.tickets(root) or []
    ids = {t["id"]: t["id"] for t in ts} | {str(t["key"]): t["id"] for t in ts if t.get("key")}
    return poll.ticket_of(ts), ids, {t["id"]: t.get("key") or t["id"] for t in ts}


def _entries(root) -> list[dict]:
    try:
        return store.read(root)
    except Exception:  # noqa: BLE001 - a damaged queue file must not take the page down
        return []


def _queue_rows(rows: list[dict]) -> list[dict]:
    running = [r for r in rows if r.get("state") == store.RUNNING]
    return running + [r for r in rows if r.get("state") == store.WAITING]


def _queue_group(r: dict) -> bool:
    """The queue's own group pull request: it splits and closes those itself, so the page does not list them."""
    return str(r.get("head") or "").startswith("orch-queue/")


def _queue_state(root, rows: list[dict], alive: bool, now: float) -> dict[str, dict]:
    """{url: {order, state, note, in_line}} for every pull request in the merge queue, from the queue's own
    picture (picture.py: the same words as `queue list`)."""
    out = {}
    for r, p in zip(rows, picture(root, alive, rows, now), strict=True):
        why = STOPPED_PAGE if p["why"] == STOPPED else _plain_why(p["why"])
        place, paused = p["place"], p["again_at"] is not None
        if p["state"] == CHECKED:
            order, state = CHECKING, "Being checked"
            where = "In the group being checked"
        else:
            order, state = IN_LINE, "In line"
            where = _nth(place)[:1].upper() + _nth(place)[1:] + (", paused" if paused else "")
        out[r["url"]] = {
            "order": (order, place),
            "state": state,
            "place": place,
            "paused": paused,
            "note": f"{where}. {why}" if why else f"{where.rstrip('.')}.",
            "why": why,
            "in_line": _since(r.get("added"), now),
        }
    return out


def _stamp(stamp) -> float | None:
    try:
        return datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _short(repo: str) -> str:
    return str(repo or "").rsplit("/", 1)[-1]


def _when(t: float, now: float, tz: tzinfo | None) -> str:
    """'09:40' today, '18 Nov 19:40' before."""
    d, today = datetime.fromtimestamp(t, tz), datetime.fromtimestamp(now, tz)
    return d.strftime("%H:%M") if d.date() == today.date() else f"{d.day} {d:%b %H:%M}"


def _days(now: float, tz: tzinfo | None) -> tuple[list[str], dict]:
    """The charts' labels (oldest first, the last one 'Today') and {date: index}."""
    today = datetime.fromtimestamp(now, tz).date()
    dates = [today - timedelta(days=DAYS - 1 - i) for i in range(DAYS)]
    labels = [f"{d.day} {d:%b}" for d in dates[:-1]] + ["Today"]
    return labels, {d: i for i, d in enumerate(dates)}


def _day(t: float | None, index: dict, tz: tzinfo | None) -> int | None:
    return None if t is None else index.get(datetime.fromtimestamp(t, tz).date())


def _sent_back(r: dict) -> bool:
    """Out of the queue by the queue itself (checks failed, a conflict ...), not taken out by someone."""
    return r.get("state") == store.OUT and not str(r.get("why") or "").lower().startswith("taken out by")


def _finished_groups(rows: list[dict]) -> list[dict]:
    """Groups the queue checked and finished, oldest first: {size, merged, ended, mins, wait, urls}."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        manual = r.get("state") == store.OUT and not _sent_back(
            r
        )  # taken out by someone: not how a group went
        if r.get("state") in store.FINISHED and r.get("taken") and _stamp(r.get("ended")) and not manual:
            groups.setdefault(str(r.get("taken")), []).append(r)  # one check run: claimed together
    out = []
    for members in groups.values():
        ended = max(_stamp(m.get("ended")) or 0 for m in members)
        taken = min(_stamp(m.get("taken")) or ended for m in members)
        waits = [ended - a for a in (_stamp(m.get("added")) for m in members) if a]
        out.append(
            {
                "size": len(members),
                "merged": sum(1 for m in members if m.get("state") == store.MERGED),
                "ended": ended,
                "mins": max(1, round((ended - taken) / 60)),
                "wait": statistics.median(waits) if waits else None,
                "urls": [m["url"] for m in members],
            }
        )
    return sorted(out, key=lambda g: g["ended"])


def _chip(r: dict, name: str, place: int | None = None, tone: str | None = None, hint: str = "") -> dict:
    c = {"label": f"#{r.get('number')}", "link": r["url"], "hint": (hint or name)[:200]}
    if place:
        c["place"] = place
    if tone:
        c["tone"] = tone
    return c


def queue_blocks(root, data: dict, alive: bool, now: float, tz: tzinfo | None = None) -> list[dict]:
    """The merge queue, one flow per repository and base branch (a project whose pull requests are grouped and
    merged together): being checked -> in line -> merged lately, each pull request a chip that opens it on GitHub.
    With nothing in the queue and nothing merged by it lately: one Merge queue block with its empty state."""
    try:
        every = store.read(root)
    except Exception:  # noqa: BLE001 - a damaged queue file must not take the page down
        every = []
    size = settings.max_group(root)
    pic = {p["url"]: p for p in picture(root, alive, every, now)}
    titles = {_key(r.get("url")): r.get("title") for r in data["prs"].values() if r.get("title")}

    def name(r: dict) -> str:
        return _cut(_clean(r.get("title") or titles.get(_key(r.get("url"))) or f"#{r.get('number')}"), 80)

    since = now - DAYS * 86400
    projects: dict[tuple[str, str], list[dict]] = {}
    for r in every:
        live = r.get("state") in (store.RUNNING, store.WAITING)
        if live or (_stamp(r.get("ended")) or 0) >= since:
            projects.setdefault((str(r.get("repo") or ""), str(r.get("base") or "")), []).append(r)
    if not projects:
        return [
            {
                "type": "list",
                "title": "Merge queue",
                "meta": f"groups of up to {size}",
                "items": [],
                "empty": {
                    "title": "Nothing in the merge queue",
                    "text": "A pull request put in the merge queue shows here with the group it is checked in.",
                    "button": {"label": "Open tickets", "to": "app:tickets"},  # ORCH-1697: one next step
                },
            }
        ]
    blocks = []
    for (repo, base), mine in sorted(projects.items(), key=lambda kv: (kv[0][0].lower(), kv[0][1])):
        running = [r for r in mine if r.get("state") == store.RUNNING]
        waiting = [r for r in mine if r.get("state") == store.WAITING]
        groups = _finished_groups(mine)
        usual = statistics.median([g["mins"] for g in groups[-20:]]) if groups else None
        # 1. being checked
        if running:
            n_groups = len({str(r.get("group") or r.get("taken") or r["url"]) for r in running})
            # the part of a split group that waits for its turn is not checked yet: its clock does not count
            checked = [r for r in running if not r.get("split")] or running
            taken = max((_since(r.get("taken"), now) or 0 for r in checked), default=0)
            mins = taken // 60
            check = {
                "label": "Being checked",
                "value": (f"Group of {len(running)}" if len(running) > 1 else "Checking 1 pull request")
                if n_groups == 1
                else f"{n_groups} groups · {len(running)} pull requests",
                "active": True,
                "items": [_chip(r, name(r)) for r in running[:CHIPS]],
            }
            text = f"checks running {minutes(taken)}" if taken else "checks starting"
            if usual:
                text += f" · usually done in about {round(usual)} min"
                check["progress"] = {
                    "value": min(mins, round(usual)),
                    "max": round(usual),
                    "label": f"Checks running {mins} of about {round(usual)} minutes",
                }
            check["text"] = text
            if len(running) > CHIPS:
                check["more"] = len(running) - CHIPS
        else:
            check = {
                "label": "Being checked",
                "value": "Nothing right now",
                "text": (paused_words(root) or "The next group starts by itself.")
                if waiting
                else "Nothing waiting.",
            }
        # a group is only ever taken by a runner: one being checked with no runner alive is a queue that died
        # at it, however long ago and with nobody in line (ORCH-5367)
        if (running and not alive) or any(pic[r["url"]]["state"] == NO_RUNNER for r in waiting):
            check["tone"] = "warn"
            check["text"], check["button"] = STOPPED_PAGE, START_AGAIN
            check.pop("progress", None)  # nothing is checked now: no bar that counts on, no live edge
            check.pop("active", None)
        # 2. in line
        line = {"label": "In line", "value": f"{len(waiting)} waiting" if waiting else "Nobody waiting"}
        if waiting:
            longest = max((_since(r.get("added"), now) or 0 for r in waiting), default=0)
            paused = sum(1 for r in waiting if pic[r["url"]]["again_at"])
            line["text"] = (f"longest {minutes(longest)}" if longest else "just joined") + (
                f" · {paused} paused" if paused else ""
            )
            items = []
            for i, r in enumerate(waiting[:CHIPS], 1):
                later = pic[r["url"]]["again_at"]
                items.append(
                    _chip(
                        r,
                        name(r),
                        place=i,
                        tone="warn" if later else None,
                        hint=name(r) + (" (paused)" if later else ""),
                    )
                )
            line["items"] = items
            if len(waiting) > CHIPS:
                line["more"] = len(waiting) - CHIPS
        # 3. merged lately
        recent = groups[-RECENT_GROUPS:]
        done = {"label": "Merged lately"}
        if recent:
            whole = sum(1 for g in recent if g["merged"] == g["size"])
            part = sum(1 for g in recent if 0 < g["merged"] < g["size"])
            done["value"] = f"{whole + part} of {len(recent)} group" + ("" if len(recent) == 1 else "s")
            waits = [g["wait"] for g in recent if g["wait"]]
            bits = [f"{part} merged in part" if part else "", f"{len(recent) - whole - part} sent back"]
            if waits:
                bits.append(f"typical wait {minutes(int(statistics.median(waits)))}")
            done["text"] = " · ".join(b for b in bits if b)

            def went(g: dict) -> tuple[str, str]:
                if g["merged"] == g["size"]:
                    return "good", "merged"
                if g["merged"]:
                    return "warn", f"{g['merged']} merged, {g['size'] - g['merged']} sent back"
                return "bad", "sent back"

            done["bars"] = [
                {
                    "value": g["size"],
                    "tone": went(g)[0],
                    "hint": f"{_when(g['ended'], now, tz)}: group of {g['size']}, {went(g)[1]} after {g['mins']} min",
                }
                for g in recent
            ]
            done["bars_label"] = f"{whole + part} of the last {len(recent)} groups merged all or in part"
            merged = sorted(
                (r for r in mine if r.get("state") == store.MERGED),
                key=lambda r: _stamp(r.get("ended")) or 0,
                reverse=True,
            )[:6]
            done["items"] = [_chip(r, name(r), tone="good") for r in merged]
            if not done["items"]:
                del done["items"]
        else:
            done.update(value="Nothing yet", text="Merged groups show here.")
        meta = (f"into {base} · " if base else "") + f"groups of up to {size}"
        block = {
            "type": "flow",
            "title": f"Merge queue: {repo}"[:60],
            "meta": meta[:60],
            "stages": [check, line, done],
        }
        if re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            block["link"] = f"https://github.com/{repo}/pulls"
        blocks.append(block)
    return blocks


def chart_blocks(root, data: dict, now: float, tz: tzinfo | None = None) -> list[dict]:
    """Two charts side by side, per day over the last two weeks: pull requests opened and merged (from what GitHub
    said about the linked ones, plus what the merge queue merged), and how the merge queue went (merged or sent back)."""
    try:
        rows = store.read(root)
    except Exception:  # noqa: BLE001
        rows = []
    labels, index = _days(now, tz)
    opened, merged = [0] * DAYS, [0] * DAYS
    merged_urls = set()
    for r in data["prs"].values():
        if _queue_group(r):
            continue
        i = _day(_stamp(r.get("created_at")), index, tz)
        if i is not None:
            opened[i] += 1
        i = _day(_stamp(r.get("merged_at")), index, tz)
        if i is not None:
            merged[i] += 1
            merged_urls.add(_key(r.get("url")))
    q_merged, q_back = [0] * DAYS, [0] * DAYS
    for r in rows:
        i = _day(_stamp(r.get("ended")), index, tz)
        if i is None:
            continue
        if r.get("state") == store.MERGED:
            q_merged[i] += 1
            if _key(r["url"]) not in merged_urls:  # merged by the queue, GitHub's date not read yet
                merged[i] += 1
                merged_urls.add(_key(r["url"]))
        elif _sent_back(r):
            q_back[i] += 1
    first = {
        "type": "chart",
        "title": "Opened and merged per day",
        "meta": f"last {DAYS} days",
        "span": "half",
        "labels": labels,
        "series": [
            {"name": "Opened", "tone": "neutral", "values": opened},
            {"name": "Merged", "tone": "good", "values": merged},
        ],
        "empty": {"title": "Nothing in the last two weeks", "text": "Linked pull requests show here by day."},
    }
    waits = [
        e - a
        for r in rows
        if r.get("state") == store.MERGED
        for a, e in [(_stamp(r.get("added")), _stamp(r.get("ended")))]
        if a and e and _day(e, index, tz) == DAYS - 1
    ]
    second = {
        "type": "chart",
        "title": "How the merge queue went",
        "meta": (
            f"typical wait today {minutes(int(statistics.median(waits)))}" if waits else f"last {DAYS} days"
        )[:60],
        "span": "half",
        "labels": labels,
        "stacked": True,
        "series": [
            {"name": "Merged", "tone": "good", "values": q_merged},
            {"name": "Sent back", "tone": "bad", "values": q_back},
        ],
        "empty": {
            "title": "The merge queue has not run lately",
            "text": "Each day shows what it merged and sent back.",
        },
    }
    return [first, second]


def build(
    root,
    running: bool | None = None,
    queue_alive: bool | None = None,
    now: float | None = None,
    tz: tzinfo | None = None,
) -> dict:
    """The page. `tz` is the time zone of the charts' days (None: this computer's)."""
    data = poll.load(root)
    if running is None:
        running = service.running_pid(root) is not None
    if queue_alive is None:
        from .cli import runner_alive

        queue_alive = runner_alive(root)
    now = time.time() if now is None else now
    entries = _entries(root)
    qrows = _queue_rows(entries)
    sent_back = [e for e in entries if e.get("red_head") or e.get("back_head")]
    owner, ids, keys = _tickets(root, data, qrows + sent_back)
    owner = {_key(u): t for u, t in owner.items()}
    repos = sorted(data["repos"].items(), key=lambda kv: kv[0].lower())
    every: list[dict] = []
    for repo, rec in repos:
        nums = set(rec.get("open") or [])
        every += [
            r
            for r in data["prs"].values()
            if r.get("repo") == repo
            and r.get("number") in nums
            and r.get("state") == "OPEN"
            and not _queue_group(r)
        ]
    # merged by the queue, GitHub not read again yet (once a minute): not open any more
    newest = {_key(e.get("url")): e.get("state") for e in entries}
    every = [r for r in every if newest.get(_key(r["url"])) != store.MERGED]
    queue = {_key(u): q for u, q in _queue_state(root, qrows, queue_alive, now).items()}
    queued_for = {_key(q["url"]): q.get("ticket") for q in reversed(qrows)}  # the first entry of each wins
    runs: list = []  # the live helper runs, read once and only when a red pull request with a ticket needs them

    def live(tk: dict | None) -> dict[str, str] | None:
        if tk and not runs:
            runs.append(_runs(root))
        return runs[0] if tk else None

    seen = {_key(r["url"]) for r in every}
    for q in qrows:  # in the queue but not read from a ticket's links: still shown, with what the queue knows
        if _key(q["url"]) not in seen:
            every.append(
                {"url": q["url"], "repo": q.get("repo"), "number": q.get("number"), "title": q.get("title")}
            )
            seen.add(_key(q["url"]))
    several = len({r.get("repo") for r in every}) > 1
    rows = []
    for r in every:
        tk = owner.get(_key(r["url"]))
        q = queue.get(_key(r["url"]))
        if q is None:
            back = None
            if r.get("status") != "draft":  # the queue's verdict, also before GitHub is read again
                back = store.back_for(entries, r["url"], r.get("head_sha") or "")
            if back:
                if tk is None and (tid := ids.get(str(back.get("ticket") or ""))):
                    tk = {"id": tid, "key": keys.get(tid, tid)}
                order, state, note = NEEDS, SENT_BACK, back_note(back, tk, live(tk))
            else:
                failed = r.get("status") == "checks failed"
                order, state, note = _pr_state(r, repair_note(tk, live(tk)) if failed else "", tk is not None)
            key, waited = (order, 0, -(r.get("number") or 0)), None
        else:
            state, note, waited = q["state"], q["note"], q["in_line"]
            key = (*q["order"], 0)
        if tk is None:  # the queue knows the ticket even when no link was read
            tid = ids.get(str(queued_for.get(_key(r["url"])) or ""))
            tk = {"id": tid, "key": keys.get(tid, tid)} if tid else None
        why = note or ""
        if several:
            why = f"{_short(r.get('repo'))} · {why}" if why else _short(r.get("repo"))
        row = {
            "cells": {
                "num": f"#{r.get('number')}",
                "pr": _cut(_clean(r.get("title") or f"#{r.get('number')}"), 200),
                "why": _cut(why, 200) or None,
                "ticket": tk["key"] if tk else None,
                "state": state[:200],
                "in_line": waited,
            },
            "link": tk["id"] if tk else r["url"],
            "links": {"num": r["url"], **({"ticket": tk["id"]} if tk else {})},
        }
        if state in TONE:
            row["tones"] = {"state": TONE[state]}
        rows.append((key, row))
    rows.sort(key=lambda kr: kr[0])
    errors = sorted({rec["error"] for _, rec in repos if rec.get("error")})
    not_connected = running and bool(errors) and errors[0] in (gh.NO_GH, gh.NOT_SIGNED_IN)
    blocks: list[dict] = []
    # what needs you first (ORCH-2632: on a phone the queue boxes pushed it below the first screen), then the merge
    # queue (owner pick B, ORCH-746), then the two charts, then every open pull request; with no open pull request the
    # queue's recent work and the charts still show when there is any, above the empty state
    # report r-1130-1253-ws: only a pull request of one of your tickets needs you; one no ticket links (opened in
    # one of your own repositories) stays in the table with "make a ticket for it". Another project's repository
    # a ticket only names never lists its open pull requests here (poll.read, ORCH-2633)
    needs = [row for key, row in rows if key[0] == NEEDS and row["cells"]["ticket"]]
    if needs:
        blocks.append(
            {
                "type": "list",
                "title": "Needs you",
                "count": len(needs),
                "items": [
                    {
                        "title": row["cells"]["pr"],
                        "subtitle": row["cells"]["why"] or row["cells"]["state"],
                        "link": row["link"],
                        "tone": "needs-you",
                    }
                    for row in needs[:50]
                ],
            }
        )
    flows = [b for b in queue_blocks(root, data, queue_alive, now, tz) if b["type"] == "flow" or every]
    charts = chart_blocks(root, data, now, tz)
    if every or flows or any(v for c in charts for x in c["series"] for v in x["values"]):
        blocks += flows + charts
    if every:
        nrepos = len({r.get("repo") for r in every})
        block = {
            "type": "table",
            "title": "Open pull requests",
            "meta": f"{len(every)} open" + (f" · {nrepos} repositories" if several else ""),
            "columns": COLUMNS,
            "rows": [row for _, row in rows[:MOST_ROWS]],
            "compact": True,
            "filter": "state",
            "fold": FOLD,
        }
        if len(rows) > MOST_ROWS:
            block["more"] = len(rows) - MOST_ROWS
        blocks.append(block)
    else:
        blocks.append(
            {
                "type": "list",
                "title": "Open pull requests",  # the loaded table's title, not the page's own again
                "meta": "0 open",
                "items": [],
                "empty": {
                    "title": "No pull requests yet",
                    "text": NOT_CONNECTED_EMPTY if not_connected else EMPTY_TEXT,
                    # not connected: the notice holds the page's one filled button (B2), this stays a quiet link
                    ("link" if not_connected else "button"): {"label": "Open tickets", "to": "app:tickets"},
                },
            }
        )
    if not not_connected:  # the merge queue means nothing to a first visit before GitHub is connected
        size = settings.max_group(root)
        blocks.append(
            {
                "type": "footnote",
                "text": f"The merge queue checks up to {size} pull requests together and merges them when the checks pass.",
            }
        )
    view: dict = {"schema": "orch.addon-view/1", "generated_at": data.get("polled_at") or poll.now()}
    view["blocks"] = blocks
    if not running:
        view["notice"] = "Pull requests are not being read right now, so what you see may be old."
        view["notice_tone"] = "warn"
        view["button"] = {"label": "Start reading", "action": {"op": "addon.start"}}
    elif errors:
        # D5 (26 Nov): the page's one notice says what happened and what to do, never a command to type or "this
        # computer" (the dashboard is used from anywhere); the helper can connect GitHub, Try again reads it anew.
        # ORCH-3736: not connected has no Try again (the watcher reads GitHub again every minute); the notice's one
        # filled button is the header link to Chat, where a helper connects GitHub (the dashboard draws a warn
        # notice with a header link and no button as that link, the header itself then shows no second copy)
        if not_connected:
            view["notice"] = NOT_CONNECTED
            view["notice_tone"] = "warn"
            view["header"] = {"link": dict(ASK_HELPER)}
        else:
            view["notice"] = errors[0]
            view["notice_tone"] = "bad"
            view["button"] = {"label": "Try again", "action": {"op": "addon.refresh"}}
    return view
