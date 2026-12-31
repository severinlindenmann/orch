"""The try-run card: a wider rule a helper set up asks the person once, on the helper's ticket (ORCH-3577).

Owner pick C (ORCH-3562 q10): a rule for the helper's own run acts at once; a wider rule (other runs' programs, a
clean beyond the helper's own throwaway folders, a rule a person allowed wider) only records what it would do (a try
run). After 3 try runs, or one try run and a day, Monitor puts ONE card on the rule's ticket (kind `monitor:rule`,
contracts/addons/question-kinds.md): what it would have stopped or removed, Turn on / Keep trying / Later.

Only a person's own answer turns it on (the core marks a person's click `person`, and the answer must be proven
here, like Usage's cards); a helper's or a script's answer never does. The card holds a hash of what the rule does:
a rule changed since the card stays a try run and asks again. Everything is written in Monitor's log and on the
ticket. Monitor's state per rule: `card` = {q, ticket, hash, state asked|keep|later|on|changed|refused, at, tries}.
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

from . import act, rules, store, words

KIND = "monitor:rule"
TURN_ON, KEEP, LATER = "Turn on", "Keep trying", "Later"
TRIES_FOR_CARD = 3  # try runs before the card (concept section 4: at least 3 matches or 1 day)
DAY_S = 86400
QUIET = ("asked", "later")  # no new card for the same rule while one waits or after Later


def count_try(rs: dict, rule: dict, now: float) -> None:
    """One more try run of this rule. A rule that changed since its last try run starts counting again (3 fresh try
    runs, or one and a fresh day, before its card)."""
    h = rules.content_hash(rule)
    if rs.get("try_hash") != h:
        rs["tries"], rs["first_try"], rs["try_hash"] = 0, now, h
    rs["tries"] = rs.get("tries", 0) + 1
    rs.setdefault("first_try", now)


def wider(rule: dict) -> bool:
    """A rule that may only act after a person's yes: a rule that slows down, stops or cleans, set up by a helper on a ticket."""
    return (
        not rule.get("builtin")
        and bool(rule.get("ticket"))
        and rule["then"]["do"] in rules.ACTS
        and str(rule.get("made_by", "")).startswith("agent:")
    )


def due(rule: dict, rs: dict, now: float) -> bool:
    """Is it time for the card? A try-run rule, enough try runs since the last card, none waiting."""
    if rule.get("state") != "trying" or not wider(rule):
        return False
    h = rules.content_hash(rule)
    card = rs.get("card") or {}
    same = card.get("hash") == h
    if same and card.get("state") in QUIET:
        return False
    base = int(card.get("tries") or 0) if same else 0  # Keep trying: 3 more try runs (or a day) from there
    since = (card.get("at") if same else None) or rs.get("first_try")
    tries = int(rs.get("tries") or 0) - base
    if tries >= TRIES_FOR_CARD:
        return True
    return tries >= 1 and isinstance(since, (int, float)) and now - since >= DAY_S


def _would(rule: dict, last: dict) -> list[str]:
    """The lines of what the try run would have done (from the rule state's last_try)."""
    n = int(last.get("count") or 0)
    if rule["then"]["do"] == "clean":
        entry = rule["then"].get("entry") or ""
        what = words.ENTRY_WORDS.get(entry, "orch folders")
        gb = last.get("gb")
        return [f"{words.count_word(n, 'folder')} of {what}" + (f" ({words.gb(gb)})" if gb else "")]
    names = ", ".join((last.get("names") or [])[:4]) or "programs"
    mem = last.get("memory_gb")
    return [f"{words.count_word(n, 'program')}: {names}" + (f" ({words.gb(mem)})" if mem else "")]


def _hhmm(t: float | None) -> str | None:
    return time.strftime("%H:%M", time.localtime(t)) if isinstance(t, (int, float)) else None


def ask(root: Path, rule: dict, rs: dict, now: float) -> dict | None:
    """Put the card on the rule's ticket. Returns the card state, or None when the ticket can not take it."""
    try:
        from orch import tickets
    except ImportError:  # no core: no card (the rule stays a try run)
        return None
    try:
        t = tickets.load(root, rule["ticket"])
    except Exception:  # noqa: BLE001 - a ticket that went away: no card; the rule ends with it
        return None
    if t.get("status") in ("done", "dropped"):
        return None
    words_ = words.plan_card(
        {
            "title": rule["title"],
            "made_by": t.get("key") or t["id"],
            "do": rule["then"]["do"],
            "limits": rule.get("limits"),
        },
        {
            "since": _hhmm(rs.get("first_try")),
            "would": _would(rule, rs.get("last_try") or {}),
            "own_only": not rule.get("wide"),
        },
    )
    h = rules.content_hash(rule)
    facts = [x[:200] for x in [*words_["lines"], words_["then"]]][:4]
    try:
        _t, q = tickets.ask(
            root,
            t["id"],
            f"{words_['question']} {words_['body']}"[:600],
            [TURN_ON, KEEP, LATER],
            TURN_ON,
            act.BY,
            kind=KIND,
            action=json.dumps({"rule": rule["id"], "hash": h}),
            facts=facts,
            if_wait="It stays a try run: it only writes down what it would do, and stops or removes nothing.",
        )
    except Exception:  # noqa: BLE001 - the core refused (a closed ticket, too many questions): try on a later look
        return None
    card = {"q": q["id"], "ticket": t["id"], "hash": h, "state": "asked", "at": now, "tries": rs.get("tries", 0)}
    store.audit(root, {"rule": rule["id"], "do": "card", "ticket": t["id"], "question": q["id"]})
    return card


def withdraw(root: Path, rs: dict | None) -> None:
    """The rule is gone: its open card is taken back, a yes on it could turn nothing on."""
    card = (rs or {}).get("card") or {}
    if card.get("state") == "asked":
        why = "The rule was removed, so there is nothing to turn on."
        act.orch_call(root, ["ask", card["ticket"], why, "--take-back", card["q"], "--by", act.BY, "--json"])


def _answer(root: Path, card: dict) -> tuple[str, str, bool] | None:
    """(answer, who, a proven person) of the card's question, or None while it is open."""
    try:
        from orch import history, tickets

        raw = tickets.load(root, card["ticket"])
        shown = history.shown_ticket(root, raw)
    except Exception:  # noqa: BLE001 - unreadable now: look again next time
        return None
    q = next((x for x in shown.get("questions") or [] if x.get("id") == card["q"]), None)
    if q is None or q.get("kind") != KIND or q.get("answer") is None:
        return None
    raw_q = next((x for x in raw.get("questions") or [] if x.get("id") == card["q"]), None)
    who = str(q.get("answered_by") or "")
    person = False
    with contextlib.suppress(Exception):
        person = who.startswith("human:") and q.get("person") is True and history.answer_proven(root, raw, raw_q)
    return str(q["answer"]), who, person


def settle(root: Path, rule: dict, rs: dict, now: float) -> str | None:
    """Act once on an answered card. Returns the new card state, or None while it waits."""
    card = rs.get("card") or {}
    if card.get("state") != "asked":
        return None
    got = _answer(root, card)
    if got is None:
        return None
    answer, who, person = got
    title = rule["title"]
    if not person:
        card["state"] = "refused"
        line = f"Monitor did not turn on rule '{title}': only the person turns on a wider rule, on its card."
    elif answer.casefold() == TURN_ON.casefold():
        if rule.get("state") != "trying" or rules.content_hash(rule) != card.get("hash"):
            card["state"] = "changed"
            line = (
                f"Monitor did not turn on rule '{title}': it changed since the card. It asks again after its try run."
            )
        else:
            act.set_state(
                root,
                {k: v for k, v in rule.items() if k not in ("braked", "off_by")},
                "on",
                {
                    "allowed_by": f"{who} {time.strftime('%Y-%m-%dT%H:%M', time.gmtime(now))}Z",
                    "allowed_hash": card["hash"],
                },
            )
            card["state"] = "on"
            per = (rule.get("limits") or {}).get("per_hour", rules.PER_HOUR_DEFAULT)
            verb = "removal" if rule["then"]["do"] == "clean" else "stop"
            line = f"Monitor: rule '{title}' is on (turned on by the person on the card). " + (
                "It writes here when it slows programs down."
                if rule["then"]["do"] == "lower"
                else f"It acts at most {per} times an hour and writes each {verb} here."
            )
    elif answer.casefold() == KEEP.casefold():
        card["state"] = "keep"
        card["at"], card["tries"] = now, rs.get("tries", 0)
        line = f"Monitor: rule '{title}' stays a try run; it asks again after {TRIES_FOR_CARD} more try runs."
    else:
        card["state"] = "later"
        line = f"Monitor: rule '{title}' stays a try run and does not ask again until it changes."
    card["answered_by"] = who[:70]
    rs["card"] = card
    store.audit(root, {"rule": rule["id"], "do": "card-answer", "answer": card["state"], "by": who[:70]})
    act.notice(root, card.get("ticket"), line)
    return card["state"]


def tend(root: Path, st: dict, all_rules: list[dict], now: float) -> list[dict]:
    """Every look: settle answered cards, then ask where a card is due. Returns what happened."""
    out = []
    for rule in all_rules:
        if not wider(rule):
            continue
        rs = st.setdefault("rules", {}).setdefault(rule["id"], {})
        try:
            got = settle(root, rule, rs, now)
            if got:
                out.append({"rule": rule["id"], "card": got})
                continue
            if due(rule, rs, now):
                card = ask(root, rule, rs, now)
                if card:
                    rs["card"] = card
                    out.append({"rule": rule["id"], "card": "asked", "question": card["q"]})
        except Exception as e:  # noqa: BLE001 - one rule's card never stops the look (holds, waits, proposals)
            out.append({"rule": rule["id"], "card": "error", "error": type(e).__name__})
    return out
