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
import io
import json
import secrets
from datetime import UTC, datetime
from pathlib import Path

from . import acts, computer, store, switching, when
from .store import Refused

KIND = "usage:rule"
APPLY, DROP = "Apply", "Drop"
# the rule changes a sentence may make; adding or removing accounts, keys and switching stay clicks on the page
VERBS = ("limit", "period", "order", "on", "off", "end", "for", "model", "together")
MAX_CHANGES = 6
KEEP = 50
SCHEMA = "orch.usage-proposals/1"


def _path(root: Path) -> Path:
    return computer.local_dir(root) / "proposals.json"


def _read(root: Path) -> dict:
    data = switching._read(_path(root))
    got = data.get("proposals") if isinstance(data, dict) else None
    return {k: v for k, v in (got or {}).items() if isinstance(v, dict)}


def _write(root: Path, props: dict) -> None:
    keep = dict(sorted(props.items(), key=lambda kv: str(kv[1].get("at") or ""))[-KEEP:])
    switching._write(_path(root), {"schema": SCHEMA, "proposals": keep})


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

    text = f"{a['label']}: {_rule_text(a['rule'], tz)}, {'on' if a['on'] else 'off'}, place {a['order']}"
    prev = a.get("prev")
    if a["rule"].get("ends") and isinstance(prev, dict) and isinstance(prev.get("limits"), list):
        try:
            text += f"; then back to {_rule_text(prev, tz)}"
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


def _hash(root: Path, ids: list[str]) -> str:
    """What the touched accounts look like now: Apply goes only while this is unchanged."""
    doc = store.load(root)
    acc = {a["id"]: {k: a.get(k) for k in ("rule", "on", "order", "prev")} for a in doc["accounts"]}
    tog = {f"together:{t['provider']}": t["limit"] for t in doc["together"]}
    part = {i: acc.get(i, tog.get(i)) for i in ids}
    return hashlib.sha256(json.dumps(part, sort_keys=True).encode()).hexdigest()


def _run(root: Path, argv: list[str]) -> dict:
    """One Usage command, its JSON answer; Refused with its own words when it says no."""
    from .cli import main

    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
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
    words = [acts.argv_for(root, verb, target, None) for verb, target in changes]
    before = store.load(root)
    with store.dry():
        for argv in words:
            _run(root, argv)
        after = store.load(root)
    ids, now, then = _lines(root, before, after)
    if not ids:
        raise Refused("That is already the rule: nothing would change.")
    return {"ids": ids, "now": now, "after": then}


def _question(said: str, after: list[str]) -> str:
    short = " ".join(said.split())
    if len(short) > 80:
        short = short[:79].rstrip() + "…"
    n = len(after)
    return f'Change the Usage rule{"s" if n > 1 else ""} as you said ("{short}")?'


def propose(
    root: Path,
    said: str,
    changes: list[str],
    by: str,
    ticket: str,
    message: str | None = None,
    at: datetime | None = None,
) -> dict:
    """Check and try the changes, keep the proposal and ask the one Apply / Drop question on the ticket."""
    from orch import tickets

    said = " ".join(str(said or "").split())
    if not said:
        raise Refused('Give the words the person said: --said "<their words>".')
    pairs = [_by_id(root, *parse_change(c)) for c in changes]
    view = preview(root, pairs)
    t = tickets.load(root, ticket)
    if tickets.is_hidden(t):
        raise Refused("The card needs a ticket the person sees (Chat's own questions do not show on Home).")
    at = at or datetime.now(UTC)
    pid = "p_" + secrets.token_hex(4)
    facts = [f"Now: {x}" for x in view["now"]] + [f"After: {x}" for x in view["after"]]
    if (
        len(facts) > 4
    ):  # the card holds four lines: one line now and one after per account, the rest summed up
        facts = facts[:3] + [f"And {len(facts) - 3} more lines: see the ticket's history after you answer."]
    _t, q = tickets.ask(
        root,
        t["id"],
        _question(said, view["after"]),
        [APPLY, DROP],
        APPLY,
        by,
        kind=KIND,
        action=json.dumps({"proposal": pid, "hash": _hash(root, view["ids"])[:16]}),
        facts=[f[:200] for f in facts],
        said=message,
    )
    props = _read(root)
    props[pid] = {
        "said": said[:300],
        "changes": [list(p) for p in pairs],
        "ids": view["ids"],
        "now": view["now"],
        "after": view["after"],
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
    """The Usage loop, every pass: a person's answer to a usage:rule card is acted on once. Agents' answers are
    never acted on."""
    from orch import tickets

    props = _read(root)
    open_ = {k: v for k, v in props.items() if v.get("state") == "asked"}
    if not open_:
        return []
    at = at or datetime.now(UTC)
    done = []
    for pid, p in open_.items():
        try:
            t = tickets.load(root, p["ticket"])
        except (Refused, OSError, KeyError):
            continue
        q = next((x for x in t.get("questions") or [] if x.get("id") == p.get("question")), None)
        if q is None or q.get("kind") != KIND or q.get("answer") is None:
            continue
        who = str(q.get("answered_by") or "")
        p["done_at"], p["done_by"] = switching._iso(at), who[:70]
        if not who.startswith("human:"):
            p["state"] = "refused"
            note = "Usage did not change the rule: only a person applies a rule said in a sentence."
        elif q["answer"] != APPLY:
            p["state"] = "dropped"
            note = "Usage rule card dropped; nothing changed."
        elif _hash(root, p.get("ids") or []) != p.get("hash"):
            p["state"] = "changed"
            note = "Usage did not apply the card: the rule changed since. Say it again for a new card."
        else:
            p["state"] = "applied"  # saved first: a crash never applies it twice
            props[pid] = p
            _write(root, props)
            note = _apply(root, p, who)
        props[pid] = p
        _write(root, props)
        with contextlib.suppress(Exception):
            tickets.log(root, t["id"], note, "agent:usage")
        done.append({"proposal": pid, "state": p["state"], "note": note})
    return done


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
