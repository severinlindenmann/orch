"""The daily summary card on Review (ORCH-4654). No AI call. Off until a person turns it on:
`orch pull-requests daily-summary on` (`[pull_requests] daily_summary = true` in `.orch/config.toml`).

Once a day, in the first round of the background watcher after 07:00 (the workspace's own time zone), orch makes
the ticket "Daily summary <day>" with one question on it: how many pull requests were merged in 24 hours, the open
tickets by status and the Health card's words. "All fine" is recommended only when all of that is known and nothing
is down.

- One card a day: a ticket with the day's title that exists already (made on another computer, or by a script)
  counts as the day's card.
- The ticket has the person as its owner, so no helper starts on it by itself. "All fine" closes it in the next
  round. Any other answer takes the owner off and leaves it in To do with the person's words, for a helper.
- A card nobody answered is replaced by the next day's card (its ticket: Won't do, Superseded).

daily.json: {"day": the last day with a card, "open": the ticket whose answer is still to be seen | null}
"""

from __future__ import annotations

import json
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import health, poll, settings, store

SETTING = "daily_summary"
KIND = "pull-requests:daily-summary"  # an add-on's own question: the Reviewer never answers it for the person
BY = "orch"
TITLE = "Daily summary "
FROM_HOUR = 7
FINE, CHANGE = "All fine", "Something to change"
SHOWN = ("active", "ready", "waiting", "review", "open")  # the open statuses, in the order of the card
NOTE = (
    "Made by orch once a day (orch pull-requests daily-summary). The summary is on the question. All fine closes "
    "this ticket. Something to change: do what the person wrote in the answer; when it does not say what, ask "
    "them here."
)


# -- the switch ----------------------------------------------------------------------------------------------
def is_on(root: Path) -> bool:
    """Off unless the file says true (an unreadable file is off)."""
    from orch import config

    return config.file_switch(root, "pull_requests", SETTING, False) is True


def set_on(root: Path, on: bool) -> bool:
    from orch import config

    config.set_key(root, "pull_requests", SETTING, bool(on))
    return bool(on)


# -- memory --------------------------------------------------------------------------------------------------
def _file(root: Path) -> Path:
    return store.folder(root) / "daily.json"


def _read(root: Path) -> dict:
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(root: Path, data: dict) -> None:
    from orch import procs

    poll._safe_dir(root, create=True)
    procs.write_text_atomic(_file(root), json.dumps(data, indent=1) + "\n")


# -- what the card says ----------------------------------------------------------------------------------------
def _merged(root: Path, github, now: float) -> tuple[str | None, bool]:
    """(the line, known): pull requests merged in 24 hours into the branch the queue last worked on. No line when
    nothing was ever in the queue."""
    row = next((r for r in reversed(store.read(root)) if r.get("repo")), None)
    names = settings.bases(root)
    if row is None or not names:
        return None, True
    base = row["base"] if row.get("base") in names else names[0]
    since = datetime.fromtimestamp(now, UTC) - timedelta(days=1)
    try:
        got = github().merged_prs(row["repo"], base, since.strftime("%Y-%m-%dT%H:%M:%SZ"))
    except Exception:  # noqa: BLE001 - no gh on this computer, a timeout, a garbled answer: said on the card
        got = None
    if got is None:
        return f"Merged into {base} in the last 24 hours: not known, GitHub did not answer", False
    n = len(got)
    return f"{n} pull request{'' if n == 1 else 's'} merged into {base} in the last 24 hours", True


def _open_tickets(all_: list[dict]) -> str:
    from orch import tickets

    n = Counter(t.get("status") for t in all_ if not str(t.get("title")).startswith(TITLE))
    parts = [f"{n[s]} {tickets.STATUS_WORDS[s]}" for s in SHOWN if n[s]]
    return "Open tickets: " + (", ".join(parts) or "none")


def summary(root: Path, github, now: float, all_: list[dict]) -> tuple[list[str], bool]:
    """(the lines of the card, whether everything is known and nothing is down)."""
    merged, known = _merged(root, github, now)
    try:
        view = health.view(root, now)
    except Exception:  # noqa: BLE001 - said on the card, as GitHub above
        view = {"blocks": [{"items": []}], "notice": "Health: not known."}
    chips = view["blocks"][0]["items"]
    lines = [merged, _open_tickets(all_), " · ".join(c["label"] for c in chips), view.get("notice")]
    fine = known and not view.get("notice") and all(c["tone"] == "good" for c in chips)
    return [x[:200] for x in lines if x], fine


# -- once a day -----------------------------------------------------------------------------------------------
def _own(ticket: dict) -> dict | None:
    """The daily question of a card orch made, None on any other ticket."""
    return next((q for q in ticket.get("questions") or [] if q.get("kind") == KIND), None)


def _settle(root: Path, data: dict) -> dict:
    """The last card was answered: All fine closes its ticket, any other answer hands it to a helper."""
    from orch import startnote, tickets
    from orch.errors import Refused

    tid = data.get("open")
    if not tid:
        return data
    try:
        t = tickets.load(root, tid)
    except Refused:  # the ticket is gone
        t = {"status": "dropped"}
    if t["status"] not in tickets.CLOSED:
        q = _own(t)
        if q is None or q.get("answer") is None or not startnote.answer_here(root, t["id"], q):
            return data
        if q["answer"] == FINE:
            tickets.set_status(root, tid, "done", BY)
        else:
            tickets.edit(root, tid, None, BY, {"owner": None})
    data = {**data, "open": None}
    _write(root, data)
    return data


def _card(root: Path, github, now: float, day: str) -> tuple[dict, bool]:
    """(the day's ticket, made now): made here unless the day has one already."""
    from orch import tickets

    title = f"{TITLE}{day}"
    all_ = tickets.list_all(root)
    mine = next((t for t in all_ if t.get("title") == title), None)
    if mine and (mine.get("questions") or mine["status"] in tickets.CLOSED):
        return mine, False
    lines, fine = summary(root, github, now, all_)
    if mine is None:  # else: the last round made the ticket and could not ask
        mine = tickets.create(
            root,
            title,
            BY,
            # a person holds it: nothing starts a helper on it between the answer and the next round
            fields={"note": NOTE, "summary": lines[0], "owner": tickets.current_actor_login()},
            human_review=False,
        )
    mine, _ = tickets.ask(
        root,
        mine["id"],
        f"{title}: anything to change?",
        [FINE, CHANGE],
        FINE if fine else None,
        BY,
        kind=KIND,
        because="Nothing above needs you" if fine else None,
        facts=lines,
    )
    return mine, True


def _day(root: Path, now: float) -> str | None:
    """Today where the workspace is, once it is FROM_HOUR; None before that."""
    from orch import chat

    local = datetime.fromtimestamp(now, UTC).astimezone(chat.tz_of(root))
    return local.date().isoformat() if local.hour >= FROM_HOUR else None


def today(root: Path, github, now: float | None = None) -> list[tuple[str, str]]:
    """For the Manager's task on Tells me (ORCH-4698): [(key, line)], what the day's card would say."""
    from orch import tickets

    now = time.time() if now is None else now
    day = _day(root, now)
    if day is None:
        return []
    return [(f"{day}:{n}", x) for n, x in enumerate(summary(root, github, now, tickets.list_all(root))[0])]


def tend(root: Path, github, now: float | None = None) -> str | None:
    """One round: see the last card's answer, then make today's card when it is due. Returns the new ticket."""
    from orch import managerparts, tickets

    data = _read(root)
    try:
        data = _settle(root, data)  # also when turned off: a card that is still open is closed by its answer
    except Exception as e:  # noqa: BLE001 - one broken ticket never holds up the next day's card
        print(f"Daily summary: {e.__class__.__name__}: {str(e)[:200]}", flush=True)
    if not is_on(root):
        return None
    now = time.time() if now is None else now
    day = _day(root, now)
    if day is None or data.get("day") == day:
        return None
    card, made = _card(root, github, now, day)
    old = data.get("open")
    _write(root, {"day": day, "open": card["id"] if _own(card) else None})
    if old and old != card["id"]:
        tickets.set_status(root, old, "dropped", BY, superseded_by=card["id"])
    if made:
        managerparts.did(root, "pull-requests-daily", "Put the daily summary on Review", card["id"])
    return card["id"] if made else None
