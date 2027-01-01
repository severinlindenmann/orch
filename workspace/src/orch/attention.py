"""Attention groups on Review (ORCH-2184, Focused review C; owner's words of 26 Nov): Quick look, Short
decision, Take your time. Plain rules on what orch already knows about a card, no AI call, no minutes.

- Take your time: a card that puts something live or asks the person to try it themselves, any card whose
  words name words or names, money, production, something that cannot be undone, logins or keys, or something
  others see (Away mode's own list, autoreview.AWAY_STAYS), a long document, or ideas to sort (ORCH-2186).
- Quick look: only with a clear hint that it is small: the Reviewer proposes to accept it, a passed test
  result, or a one-tap question; and never with anything from the Take-your-time list.
- Short decision: everything else. A card orch cannot read plainly (unknown risk) is never a Quick look.

Groups only order the work. They never answer, accept or close anything: what passes by itself stays the
Reviewer setting (workflow.reviewer / reviewer_mode), and neither the Reviewer nor Away mode reads this
module.

What waits (ORCH-5059, three groups the Review list is ordered by, facts only, no AI call): Work waits, Look
at the result, Can wait. A result to look at is its own group. Any other card is "Work waits" when work
stopped, when orch itself holds something on it (a release), when another ticket waits on its ticket
(`orch wait <id> --on ticket:<this>`), or when its ticket still has an open step and does not wait for a
time. Everything else can wait: a question on a ticket that waits for a time (ORCH-7022),
a question on a ticket with nothing left to do, a new request that starts no work yet.

`week(root)` counts, for the last 7 days, what tells whether quick answers were too quick: answers taken
back (undos), finished work sent back after it was accepted, and deadlines (`orch ask --due`) that passed
unanswered.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path

GROUPS = {"quick": "Quick look", "short": "Short decision", "time": "Take your time"}
GROUP_ORDER = tuple(GROUPS)
DOC_WORDS_LONG = 300  # a document longer than this is not read in a glance
ROUND = 5  # cards in one round (owner, 26 Nov)

# why a card is in its group, in plain words (the card shows "In <group>: <why>.")
_WHY_HITS = {
    "words or names": "it is about words or names",
    "money": "costs money",
    "production": "goes live or out to others",
    "cannot be undone": "hard to take back",
    "logins or keys": "touches logins or keys",
    "outside-visible": "others can see it",
}
VAGUE = "a go-ahead without the steps"  # Away mode's hit for words that do not say what happens: never quick
_WHY_KIND = {"put_live": "it puts something live", "try_yourself": "you try it yourself"}


def _strings(v, depth: int = 0) -> list[str]:
    if depth > 6:
        return ["\x00"]  # too deep to read: never plain, so never a Quick look
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x, depth + 1)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x, depth + 1)]
    return []


def _doc_words(card: dict) -> int:
    pv = card.get("preview") if isinstance(card.get("preview"), dict) else {}
    return sum(len(s.split()) for s in _strings(pv))


def group_of(item: dict) -> dict:
    """{group: quick|short|time, name, why} for one `orch review list` item (review.stack's row)."""
    from orch import autoreview

    item = item if isinstance(item, dict) else {}
    card = item.get("card") if isinstance(item.get("card"), dict) else {}
    kind = (item.get("card_kind") or {}).get("kind") if isinstance(item.get("card_kind"), dict) else None
    text = unicodedata.normalize(
        "NFKC",
        " ".join(
            _strings([item.get("text"), card, item.get("links"), item.get("facts"), item.get("if_wait")])
        ),
    )

    def out(group: str, why: str) -> dict:
        return {"group": group, "name": GROUPS[group], "why": why}

    if kind in _WHY_KIND:
        return out("time", _WHY_KIND[kind])
    if isinstance(item.get("ideas"), list) and item["ideas"]:  # ORCH-2186: one by one, Keep / Later / No
        return out("time", "you sort the ideas yourself")
    hits = autoreview._away_hits(text)
    risky = [h for h in hits if h != VAGUE]
    if risky:
        return out("time", _WHY_HITS.get(risky[0], risky[0]))
    if kind in ("document", "result") and _doc_words(card) > DOC_WORDS_LONG:
        return out("time", "long to read")
    plain = bool(autoreview.PLAIN_TEXT.fullmatch(text)) and len(text) <= autoreview.AWAY_TEXT_MAX
    if plain and not hits and kind != "stuck":  # a vague go-ahead is not known to be small
        pr = item.get("proposal") if isinstance(item.get("proposal"), dict) else {}
        if pr.get("verdict") == "accept":
            return out("quick", "the Reviewer proposes to accept")
        if kind == "check_result" and _passed(card):
            return out("quick", "small and tested")
        if item.get("one_tap") is True:
            return out("quick", "one tap, and you can undo it")
    return out("short", "one clear question" if kind in ("question", "choice") else "needs a look")


WAITS = {"work": "Work waits", "result": "Look at the result", "can_wait": "Can wait"}
WAITS_ORDER = tuple(WAITS)
_RESULT_LANES = ("look", "proposed")
_ORCH_HOLDS = ("agent:release-keeper",)  # orch's own questions that hold a release until they are answered


def waits_of(item: dict, ticket: dict | None = None, waited_by: list[str] | None = None) -> dict:
    """{group: work|result|can_wait, name, holds} for one stack item. `ticket` is the asking ticket,
    `waited_by` the keys of the open tickets that wait on it. `holds` names what waits, in a few words,
    and is "" outside "Work waits"."""
    item = item if isinstance(item, dict) else {}
    ticket = ticket if isinstance(ticket, dict) else {}
    ck = item.get("card_kind") if isinstance(item.get("card_kind"), dict) else {}

    def out(group: str, holds: str = "") -> dict:
        return {"group": group, "name": WAITS[group], "holds": holds}

    if ck.get("lane") in _RESULT_LANES:
        return out("result")
    if ck.get("kind") == "stuck":
        return out("work", "work stopped")
    if item.get("new_request"):  # starts no work here until the person says Do it
        r = (ticket.get("ext") or {}).get("relay") or {}
        if not str(r.get("from") or "").startswith("ws_"):
            return out("can_wait")
        # ORCH-6418: but the workspace that asked waits for the answer
        return out("work", f"{r.get('from_name') or 'another workspace'} waits")
    if ck.get("kind") == "put_live" or item.get("asked_by") in _ORCH_HOLDS:
        return out("work", "holds a release")
    others = [k for k in waited_by or [] if isinstance(k, str) and k]
    if others:
        return out("work", f"holds {others[0]}" if len(others) == 1 else f"holds {len(others)} tickets")
    if _waits_for_a_time(ticket):  # ORCH-7022: its work goes on at that time, not at the answer
        return out("can_wait")
    steps = [c for c in ticket.get("checklist") or [] if isinstance(c, dict)]
    if any(not c.get("done") and not c.get("wont_do") for c in steps):
        pr = _open_pr(ticket)
        return out("work", f"holds {pr}" if pr else "holds a task")
    return out("can_wait")


def _waits_for_a_time(ticket: dict) -> bool:
    w = ticket.get("waiting_on")
    if ticket.get("status") != "waiting" or not isinstance(w, dict) or w.get("kind") != "time":
        return False
    return str(w.get("until") or "") >= datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _open_pr(ticket: dict) -> str:
    """ "#5925" for the ticket's first linked pull request that is not merged or closed, else ""."""
    for r in ticket.get("refs") or []:
        if (
            isinstance(r, dict)
            and r.get("kind") == "github-pr"
            and r.get("status") not in ("merged", "closed")
        ):
            m = re.search(r"/pull/([0-9]+)", str(r.get("url") or ""))
            if m:
                return f"#{m.group(1)}"
    return ""


def waited_on(rows: list[dict]) -> dict[str, list[str]]:
    """ticket id -> the keys of the open tickets that wait on it (`orch wait <id> --on ticket:<other>`).
    `rows` are tickets or index rows; a wait may name the other ticket by id or by key."""
    by_ref = {}
    for r in rows:
        if isinstance(r, dict) and isinstance(r.get("id"), str):
            by_ref[r["id"]] = r["id"]
            if r.get("key"):
                by_ref[str(r["key"]).upper()] = r["id"]
    out: dict[str, list[str]] = {}
    for r in rows:
        if not isinstance(r, dict) or r.get("status") in ("done", "dropped"):
            continue
        key = str(r.get("key") or r.get("id"))
        more = r.get("waits") if isinstance(r.get("waits"), list) else []
        for w in [r.get("waiting_on"), *more]:  # several waits: `orch wait --also`
            if not isinstance(w, dict) or w.get("kind") != "ticket":
                continue
            ref = str(w.get("ref") or "")
            other = by_ref.get(ref) or by_ref.get(ref.upper())
            if other and other != r.get("id") and key not in out.get(other, []):
                out.setdefault(other, []).append(key)
    return out


def waits_rank(item: dict) -> int:
    """Where a stack item sorts: Work waits first, then results, then what can wait."""
    group = (item.get("waits") or {}).get("group") if isinstance(item, dict) else None
    return WAITS_ORDER.index(group) if group in WAITS else 0


def _passed(card: dict) -> bool:
    """A test result that says it passed: a done status and no red or warning chip."""
    pv = card.get("preview") if isinstance(card.get("preview"), dict) else {}
    st = pv.get("status") if isinstance(pv.get("status"), dict) else {}
    chips = [c for c in pv.get("chips") or [] if isinstance(c, dict)]
    if st and st.get("tone") not in (None, "done"):
        return False
    if any(c.get("tone") in ("bad", "warn") for c in chips):
        return False
    return bool(st) or bool(chips)


def tag(items: list[dict]) -> list[dict]:
    """Adds `attention` to every stack item (additive; old readers ignore it). Returns the same list."""
    for it in items:
        it["attention"] = group_of(it)
    return items


# ---------------------------------------------------------------- the weekly measure


def _at(s) -> datetime | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def week(root: Path, now: datetime | None = None) -> dict:
    """{since, undos, sent_back_later, missed_deadlines}: counts for the 7 days up to now.
    undos: history lines "Undone by you: ..." (an answer or accept of the Reviewer or Away mode taken back).
    sent_back_later: finished work opened again after it was done ("Status done -> ...").
    missed_deadlines: questions whose `due` passed in these 7 days before anyone answered."""
    from orch import autoreview, history, tickets

    now = (now or datetime.now(UTC)).astimezone(UTC)
    since = now - timedelta(days=7)
    undos = back = missed = 0
    for t in tickets.list_all(root):
        if not isinstance(t, dict):
            continue
        for h in history.lines(root, t):
            if not isinstance(h, dict):
                continue
            at = _at(h.get("at"))
            if at is None or not (since <= at <= now):
                continue
            text = str(h.get("text") or "")
            if text.startswith(autoreview.UNDONE_LINE):
                undos += 1
            elif text.startswith("Status done -> "):
                back += 1
        for q in t.get("questions") or []:
            if not isinstance(q, dict):
                continue
            due = _at(q.get("due"))
            if due is None or not (since <= due <= now):
                continue
            # a plain answer sets answered_at only ("at" comes with a card's decision); a question taken
            # back in time was settled too (ORCH-5067: both counted as missed)
            took = q.get("taken_back") if isinstance(q.get("taken_back"), dict) else {}
            settled = _at(took.get("at"))
            if settled is None and q.get("answer") is not None:
                settled = _at(q.get("answered_at") or q.get("at"))
            if settled is None or settled > due:
                missed += 1
    return {
        "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "undos": undos,
        "sent_back_later": back,
        "missed_deadlines": missed,
    }
