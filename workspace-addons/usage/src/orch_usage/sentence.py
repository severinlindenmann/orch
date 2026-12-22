"""Rules said in a sentence (stage 3 of the Usage run): one card with the rule before and after, Apply or Drop.

The person says a rule in Chat or on the phone ("lindenmann only 20 % until the weekly reset"). The helper turns the
words into the same changes a click on the Usage page makes and runs `orch usage propose`:

    orch usage propose --said "<the person's words>" [--ticket <id>] [--message <chat message id>] \\
        --change "limit lindenmann:week:20%" --change "end lindenmann:reset"

Usage checks every change like a click (acts.argv_for), tries them together on a copy of the accounts
(store.dry: nothing is written), and asks ONE question on the ticket: kind `usage:rule`, options Apply and Drop, the
rule now and after as its "What matters" lines. The helper never applies a rule itself.

When a person answers (any surface: dashboard, Home, phone), the Usage loop acts once (`act_on_answers`, every pass):
Apply runs the same commands with the person as the one who changed it, each change lands in the history with the
words said; Drop changes nothing. A rule that changed since the card was made is not applied (the ticket says so).

`proposals.json` in the workspace's own Usage folder: {"schema": "orch.usage-proposals/1", "proposals": {<id>: {
"said", "changes": [[verb, target]], "now": [lines], "after": [lines], "hash", "ticket", "question", "at", "by",
"state": "asked" | "applied" | "dropped" | "changed" | "refused", "done_at", "done_by"}}}. Never a key or login.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

from . import acts, capture, computer, store, switching, when
from .store import Refused

KIND = "usage:rule"
APPLY, DROP = "Apply", "Drop"
# the rule changes a sentence may make; adding or removing accounts, keys and switching stay clicks on the page
VERBS = ("limit", "period", "order", "on", "off", "end", "for", "model", "together")
MAX_CHANGES = 6
_FACTS, _FACT_LEN = 4, 200  # orch ask --fact: at most 4 lines of 200 characters
KEEP = 50
OPEN = ("asked", "applying")
STUCK_MINUTES = 10  # an Apply that was cut off (the computer stopped) is said on the ticket, never redone
SCHEMA = "orch.usage-proposals/1"


def _path(root: Path) -> Path:
    return computer.local_dir(root) / "proposals.json"


def _read(root: Path) -> dict:
    data = switching._read(_path(root))
    got = data.get("proposals") if isinstance(data, dict) else None
    return {k: v for k, v in (got or {}).items() if isinstance(v, dict)}


def _write(root: Path, props: dict) -> None:
    """Open cards are always kept (their answer must still act); of the finished ones the newest KEEP."""
    done = [kv for kv in props.items() if kv[1].get("state") not in OPEN]
    done = sorted(done, key=lambda kv: str(kv[1].get("at") or ""))[-KEEP:]
    keep = {**dict(done), **{k: v for k, v in props.items() if v.get("state") in OPEN}}
    doc = {"schema": SCHEMA, "proposals": keep}
    tid = switching._read(_path(root)).get("ticket")
    if isinstance(tid, str):
        doc["ticket"] = tid
    switching._write(_path(root), doc)


TITLE = "Usage rules"
NOTE = (
    "Usage puts a card here for every rule you say in Chat or on the phone: the rule now and after, "
    "Apply or Drop. Nothing changes until you pick Apply."
)


def card_ticket(root: Path, asked: str | None) -> str:
    """The ticket the card goes on (owner 4 Dec, q1 on ORCH-3037: A). A ticket the person sees when one is
    given; for Chat (its own questions never reach Home or the phone), the phone or none: the one Usage rules
    ticket of this workspace, made the first time and again when it was closed."""
    from orch import tickets

    if asked:
        t = tickets.load(root, asked)
        if not tickets.is_hidden(t):
            return t["id"]
    with _locked(root):
        doc = switching._read(_path(root))
        tid = doc.get("ticket")
        if isinstance(tid, str):
            try:
                if tickets.load(root, tid).get("status") not in ("done", "dropped"):
                    return tid
            except (Refused, OSError):
                pass
        t = tickets.create(root, TITLE, "agent:usage", fields={"note": NOTE})
        doc = {**doc, "schema": SCHEMA, "ticket": t["id"]}
        doc.setdefault("proposals", {})
        switching._write(_path(root), doc)
        return t["id"]


@contextlib.contextmanager
def _locked(root: Path):
    """One reader-writer of proposals.json at a time (the loop, `run --once`, a new card)."""
    d = computer.local_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    with computer.held(d / ".proposals.lock", wait=30, busy="Another Usage pass handles the rule cards."):
        yield


def parse_change(text: str) -> tuple[str, str]:
    """'limit lindenmann:week:20%' -> ('limit', 'lindenmann:week:20%'), checked like a click."""
    verb, _, target = " ".join(str(text or "").split()).partition(" ")
    verb = verb.lower()
    if verb not in VERBS:
        raise Refused(
            f"'{verb or text}' is not a rule change a sentence can make. Use one of: {', '.join(VERBS)}."
        )
    return verb, target


def _by_id(root: Path, verb: str, target: str) -> tuple[str, str]:
    """The helper names an account as the person does ('lindenmann', or its number); a click names its id."""
    if verb == "together":
        return verb, target
    name, sep, rest = target.partition(":")
    a = store.find(store.load(root)["accounts"], name.strip())  # refuses an account Usage does not know
    return verb, a["id"] + sep + rest


def _line(a: dict, tz) -> str:
    from .cli import _rule_text

    text = f"{a['label']}: {_rule_text(a['rule'], tz, a['type'] == 'subscription')}, {'on' if a['on'] else 'off'}, place {a['order']}"
    prev = a.get("prev")
    if a["rule"].get("ends") and isinstance(prev, dict) and isinstance(prev.get("limits"), list):
        try:
            text += f"; then back to {_rule_text(prev, tz, a['type'] == 'subscription')}"
        except (KeyError, TypeError):
            pass
    return text + "."


def _together_line(t: dict) -> str:
    return f"{store.together_label(t['provider'])}: {store.fmt_value(t['limit']['value'], '$')} per {store.PERIOD_WORDS[t['limit']['period']]}."


def _lines(root: Path, before: dict, after: dict) -> tuple[list[str], list[str], list[str]]:
    """(ids touched, lines now, lines after) for the accounts and provider limits the changes touch."""
    tz = when.zone(root)
    ids, now, then = [], [], []
    old = {a["id"]: a for a in before["accounts"]}
    for a in after["accounts"]:
        b = old.get(a["id"])
        if b is not None and _same(a, b):
            continue
        ids.append(a["id"])
        now.append(_line(b, tz) if b is not None else f"{a['label']}: not listed yet.")
        then.append(_line(a, tz))
    old_t = {t["provider"]: t for t in before["together"]}
    new_t = {t["provider"]: t for t in after["together"]}
    for prov in sorted(set(old_t) | set(new_t)):
        if old_t.get(prov) == new_t.get(prov):
            continue
        ids.append(f"together:{prov}")
        label = store.together_label(prov)
        now.append(_together_line(old_t[prov]) if prov in old_t else f"{label}: no limit.")
        then.append(_together_line(new_t[prov]) if prov in new_t else f"{label}: no limit.")
    return ids, now, then


def _same(a: dict, b: dict) -> bool:
    keys = ("rule", "on", "order", "prev")
    return json.dumps({k: a.get(k) for k in keys}, sort_keys=True) == json.dumps(
        {k: b.get(k) for k in keys}, sort_keys=True
    )


def _named(changes: list[tuple[str, str]]) -> list[str]:
    """Every account or provider limit a change names, also one it would leave as it is."""
    out = []
    for verb, target in changes:
        key = f"together:{target.partition(':')[0]}" if verb == "together" else target.partition(":")[0]
        if key not in out:
            out.append(key)
    return out


def _hash(root: Path, ids: list[str]) -> str:
    """What the named accounts look like now: Apply goes only while this is unchanged."""
    doc = store.load(root)
    acc = {a["id"]: {k: a.get(k) for k in ("rule", "on", "order", "prev")} for a in doc["accounts"]}
    tog = {f"together:{t['provider']}": t["limit"] for t in doc["together"]}
    part = {i: acc.get(i, tog.get(i)) for i in ids}
    return hashlib.sha256(json.dumps(part, sort_keys=True).encode()).hexdigest()


def _run(root: Path, argv: list[str]) -> dict:
    """One Usage command, its JSON answer; Refused with its own words when it says no."""
    from .cli import main

    with capture.printed() as out:  # this thread's prints only: the loop and other page requests keep theirs
        code = main(["--dir", str(root), *argv, "--json"])
    try:
        ans = json.loads(out.getvalue().strip().splitlines()[-1]) if out.getvalue().strip() else {}
    except (ValueError, IndexError):
        ans = {}
    if code != 0:
        raise Refused(str(ans.get("error") or "Usage could not make that change."))
    return ans if isinstance(ans, dict) else {}


def preview(root: Path, changes: list[tuple[str, str]]) -> dict:
    """The changes tried together on a copy of the accounts: {"ids", "now", "after"}. Nothing is written."""
    if not changes:
        raise Refused('Say what to change, e.g. --change "limit lindenmann:week:20%".')
    if len(changes) > MAX_CHANGES:
        raise Refused(f"One card holds at most {MAX_CHANGES} changes. Make two cards.")
    changes = [_by_id(root, verb, target) for verb, target in changes]
    for verb, target in changes:
        acts.argv_for(root, verb, target, None)  # every shape checked before anything is tried
    before = store.load(root)
    with store.dry():
        for (
            verb,
            target,
        ) in changes:  # one after the other, like Apply: an order move counts from the last one
            _run(root, acts.argv_for(root, verb, target, None))
        after = store.load(root)
    ids, now, then = _lines(root, before, after)
    if not ids:
        raise Refused("That is already the rule: nothing would change.")
    named = [i for i in _named(changes) if i not in ids]
    return {"ids": ids + named, "now": now, "after": then, "lasts": lasts(root, before, after)}


def lasts(root: Path, before: dict, after: dict, at: datetime | None = None) -> str | None:
    """ORCH-3065: what the change means for how long the work lasts at today's pace, in one sentence:
    "Lead then lasts until Mon 14:00 instead of Tue 21:00." None when the forecast cannot be made."""
    from . import forecast
    from .readers import cswap

    at = at or datetime.now(UTC)
    try:
        try:
            found = cswap.read() or []
        except cswap.ReaderError:
            found = []
        use = forecast.use_from_found(before["accounts"], found)
        memory = switching._read(switching.memory_path(root))
        old = forecast.compute(root, before["accounts"], use, memory, at)
        new = forecast.compute(root, after["accounts"], use, memory, at)
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return None
    if all(r["state"] == "unknown" for r in old["kinds"] + new["kinds"]):
        return None  # no use read: nothing to say about how long the work lasts
    lines = forecast.change_lines(old, new, when.zone(root))
    return " ".join(lines) if lines else "How long each kind of work lasts stays the same."


def _cut(text: str, n: int) -> str:
    """At most n characters, cut at a word (ORCH-3055: never mid-word), with … when cut."""
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    head = text[: n - 1]
    if " " in head and not text[n - 1].isspace():
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:.-") + "…"


def _parts(words: str) -> list[str]:
    """The parts of an account's line; a comma inside brackets ("90% (5 hours, default)") does not split one."""
    return re.split(r", (?![^(]*\))", words.rstrip("."))


def _pair(now: str, after: str) -> str:
    """One account, now and after on one line: "lindenmann: 98% per week → 85% per week." Parts both lines
    share (on, place 2) are left out, so the line says only what Apply changes."""
    label, sep, rest = now.partition(": ")
    a_label, a_sep, a_rest = after.partition(": ")
    if not sep or not a_sep or label != a_label:
        return f"{now.rstrip('.')} → {after}"
    old, new = _parts(rest), _parts(a_rest)
    if len(old) == len(new) and old != new:  # the same parts: only the ones that change
        old, new = zip(*[(o, n) for o, n in zip(old, new, strict=True) if o != n], strict=True)
        return f"{label}: {', '.join(old)} → {', '.join(new)}."
    # the end first: a stop that is new stands right after the other stops, so the line names the stops before and after
    while len(old) > 1 and len(new) > 1 and old[-1] == new[-1]:
        old, new = old[:-1], new[:-1]
    while len(old) > 1 and len(new) > 1 and old[0] == new[0]:
        old, new = old[1:], new[1:]
    return f"{label}: {', '.join(old)} → {', '.join(new)}."


def _facts(now: list[str], after: list[str], then: str | None = None) -> list[str]:
    """The card's "What matters" lines (at most four of 200 characters). One or two accounts: a Now and an
    After line each. More: one line per account with now and after; past four accounts, two or more share
    a line, so every account's change stays on the card (ORCH-3055: three accounts hid every After line).
    `then` (ORCH-3065): what it means for how long the work lasts, as the last line; it takes one of the four."""
    room = _FACTS - (1 if then else 0)
    tail = [_cut(f"Then: {then}", _FACT_LEN)] if then else []
    if len(now) * 2 <= room:
        return (
            [_cut(f"Now: {x}", _FACT_LEN) for x in now]
            + [_cut(f"After: {x}", _FACT_LEN) for x in after]
            + tail
        )
    pairs = [_pair(a, b) for a, b in zip(now, after, strict=False)]
    per = -(-len(pairs) // room)  # accounts per line, rounded up
    lines = [" ".join(pairs[i : i + per]) for i in range(0, len(pairs), per)]
    if any(len(x) > _FACT_LEN for x in lines):  # a cut line would hide what Apply does
        if then:
            return _facts(now, after)  # the accounts' change comes first; the forecast stays in the history
        raise Refused("This changes too many accounts to show on one card. Make two cards.")
    return lines + tail


def _question(said: str, after: list[str]) -> str:
    short = _cut(said, 80)
    n = len(after)
    return f'Change the Usage rule{"s" if n > 1 else ""} as you said ("{short}")?'


def propose(
    root: Path,
    said: str,
    changes: list[str],
    by: str,
    ticket: str | None,
    message: str | None = None,
    at: datetime | None = None,
) -> dict:
    """Check and try the changes, keep the proposal and ask the one Apply / Drop question on the ticket."""
    from orch import tickets

    said = " ".join(str(said or "").split())
    if not said:
        raise Refused('Give the words the person said: --said "<their words>".')
    tickets.no_secret(root, said, "sentence")  # before anything: the words are kept with the card (ORCH-3055)
    pairs = [_by_id(root, *parse_change(c)) for c in changes]
    for verb, target in pairs:
        pct = re.fullmatch(r"[^:]+:[^:]+:(\d+(?:\.\d+)?)%(?::.*)?", target) if verb == "limit" else None
        if pct and float(pct.group(1)) > 100:
            raise Refused("A stop is at most 100%. Say it again with a number up to 100.")
    same = [list(x) for x in pairs]
    for v in _read(root).values():
        if v.get("state") == "asked" and v.get("changes") == same:
            raise Refused(f"The same card is already waiting ({v.get('question')} on {v.get('ticket')}).")
    view = preview(root, pairs)
    t = tickets.load(root, card_ticket(root, ticket))
    at = at or datetime.now(UTC)
    pid = "p_" + secrets.token_hex(4)
    facts = _facts(view["now"], view["after"], view.get("lasts"))
    _t, q = tickets.ask(
        root,
        t["id"],
        _question(said, view["after"]),
        [APPLY, DROP],
        APPLY,
        by,
        kind=KIND,
        action=json.dumps({"proposal": pid, "hash": _hash(root, view["ids"])[:16]}),
        facts=facts,
        said=message,
    )
    with _locked(root):
        props = _read(root)
        props[pid] = {
            "said": said[:300],
            "changes": [list(p) for p in pairs],
            "ids": view["ids"],
            "now": view["now"],
            "after": view["after"],
            "lasts": view.get("lasts"),
            "hash": _hash(root, view["ids"]),
            "ticket": t["id"],
            "question": q["id"],
            "at": switching._iso(at),
            "by": by[:70],
            "state": "asked",
        }
        _write(root, props)
    return {"proposal": pid, "ticket": t["id"], "question": q["id"], **view}


def act_on_answers(root: Path, at: datetime | None = None) -> list[dict]:
    """The Usage loop, every pass: a person's answer to a usage:rule card is acted on once. An answer a helper
    wrote (no `person` mark from the core, whatever answered_by says) is never applied."""
    from orch import history, tickets

    if not any(v.get("state") in OPEN for v in _read(root).values()):
        return []
    at = at or datetime.now(UTC)
    done = []
    with _locked(root):
        props = _read(root)
        for pid, p in props.items():
            if p.get("state") == "applying":  # cut off in the middle earlier: say so once, never redo it
                since = str(p.get("done_at") or "")
                if since and switching._iso(at) > _later(since, STUCK_MINUTES):
                    p["state"] = "stopped"
                    note = (
                        "Usage stopped while it applied a rule card. Look at the Usage page and its history."
                    )
                    _say(root, p, note)
                    done.append({"proposal": pid, "state": p["state"], "note": note})
                continue
            if p.get("state") != "asked":
                continue
            try:  # as the core shows it: an answer synced from elsewhere and not proven here is no person's
                raw = tickets.load(root, p["ticket"])
                t = history.shown_ticket(root, raw)
            except (Refused, OSError, KeyError):
                continue
            q = next((x for x in t.get("questions") or [] if x.get("id") == p.get("question")), None)
            if q is None or q.get("kind") != KIND or q.get("answer") is None:
                continue
            raw_q = next((x for x in raw.get("questions") or [] if x.get("id") == p.get("question")), None)
            who = str(q.get("answered_by") or "")
            p["done_at"], p["done_by"] = switching._iso(at), who[:70]
            person = q.get("person") is True and history.answer_proven(root, raw, raw_q)
            if not who.startswith("human:") or not person:
                p["state"] = "refused"
                note = "Usage did not change the rule: only a person applies a rule said in a sentence."
            elif q["answer"] != APPLY:
                p["state"] = "dropped"
                note = "Usage rule card dropped; nothing changed."
            elif _hash(root, p.get("ids") or []) != p.get("hash"):
                p["state"] = "changed"
                note = "Usage did not apply the card: the rule changed since. Say it again for a new card."
            else:
                p["state"] = "applying"  # saved first: a crash in the middle is said, never applied twice
                _write(root, props)
                note = _apply(root, p, who)
            _write(root, props)
            _say(root, p, note)
            done.append({"proposal": pid, "state": p["state"], "note": note})
        _write(root, props)
    return done


def _later(iso: str, minutes: int) -> str:
    from datetime import timedelta

    try:
        return switching._iso(store.to_time(iso) + timedelta(minutes=minutes))
    except (TypeError, ValueError):
        return iso


def _say(root: Path, p: dict, note: str) -> None:
    from orch import tickets

    with contextlib.suppress(Exception):
        tickets.log(root, p["ticket"], note, "agent:usage")


def _apply(root: Path, p: dict, who: str) -> str:
    applied = 0
    try:
        for verb, target in p.get("changes") or []:
            _run(root, acts.argv_for(root, verb, target, who))
            applied += 1
    except Refused as e:
        p["state"] = "refused" if applied == 0 else "applied"
        left = len(p.get("changes") or []) - applied
        return f"Usage applied {applied} of {applied + left} changes, then stopped: {e}"[:400]
    p["state"] = "applied"
    row = {
        "at": store.now(),
        "who": who[:70],
        "what": "rule changed as said",
        "account": None,
        "label": "Usage",
        "before": None,
        "after": None,
        "why": p.get("said", "")[:200],
    }
    store._append_history(root, [row])
    return "Usage rule applied as you said: " + " ".join(p.get("after") or [])[:300]
