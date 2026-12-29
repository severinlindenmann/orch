"""One Save for many changes on the Usage page (ORCH-83, owner picked draft C on 6 Dec).

The page keeps every change the person makes (a stop, a limit, an order, on or off, kinds of work ...) until they press
Save, then sends them all at once through the dashboard's Save (`orch usage act save --value=<revision> -- <item>`,
the list on stdin). Each change is one of the page's own act verbs with its plain target, checked by
`acts.argv_for` exactly like a single click, and run as the same CLI command, so the rules, refusals and history
lines stay the CLI's own.

All changes are checked before the first one runs. They then run in the order sent; when one is refused the rest
are not run and the answer says which were saved and why the next was not, so the page keeps only the unsaved ones.

The revision covers only what a person sets (on, order, rule, what is left, the ends, the switch and the spread),
not what the readers fill in, so a Save is not refused just because the use was read again meanwhile.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import acts, capture, store
from .store import Refused

# the verbs one Save may hold: rules only. Adding, removing, keys, checks and warnings stay their own click.
VERBS = (
    "limit",
    "stop",
    "period",
    "order",
    "on",
    "off",
    "end",
    "for",
    "model",
    "together",
    "left",
    "switching",
    "share",
)
MAX_CHANGES = 60
_NO_ACCOUNT = ("switching", "share", "together")  # their target names no account
_FIELDS = ("id", "on", "order", "rule", "prev", "left", "credit_ends", "removed")


def item() -> str:
    """The page's opaque item for its one Save (the dashboard's `e_` + 24 hex)."""
    return "e_" + hashlib.sha256(b"usage-rules").hexdigest()[:24]


def is_item(target: str) -> bool:
    return target == item()


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return ""


def revision(root: Path) -> str:
    """Changes when a rule changes (here, from the command line, by a sentence card or an ending rule)."""
    accounts = store.load(root)["accounts"]
    rules = [{k: a.get(k) for k in _FIELDS} for a in sorted(accounts, key=lambda a: a["id"])]
    d = store.ensure(root)
    text = json.dumps(rules, sort_keys=True) + _read(d / "settings.json") + _read(d / "share.json")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse(text: str) -> list[tuple[str, str]]:
    """{"changes": [[verb, target], ...]} -> the pairs, each checked for shape (not yet run)."""
    try:
        form = json.loads(text)
    except ValueError:
        form = None
    changes = form.get("changes") if isinstance(form, dict) else None
    if not isinstance(changes, list) or not changes:
        raise Refused("There is nothing to save. Reload the page and try again.")
    if len(changes) > MAX_CHANGES:
        raise Refused(f"Save at most {MAX_CHANGES} changes at once.")
    out = []
    for c in changes:
        if not (isinstance(c, list) and len(c) == 2 and all(isinstance(x, str) for x in c)):
            raise Refused(acts.NOT_THIS)
        verb, target = c
        if verb not in VERBS:
            raise Refused(acts.NOT_THIS)
        out.append((verb, target))
    return out


def save(root: Path, who: str, rev: str, text: str, run) -> dict:
    """Run every change in order. `run(words)` runs one CLI command and returns (exit code, its JSON answer).
    Answers {"saved": n, "of": total, "revision", "changed", "refused": None | {"index", "error"}, "hints": [...]}.
    `hints`: what a saved change's own answer tells the person on top (each sentence once), for the page to show."""
    if rev != revision(root):
        raise Refused("Usage changed since the page was opened. Reload it, then make your changes again.")
    changes = parse(text)
    # check every target's shape and account before the first change runs (argv_for refuses a bad shape)
    accounts = [a for a in store.load(root)["accounts"] if not a.get("removed")]
    for verb, target in changes:
        acts.argv_for(root, verb, target, who)
        if verb not in _NO_ACCOUNT:
            store.find(accounts, target.split(":", 1)[0])  # refused: that account is not there (any more)
    saved, refused, changed = 0, None, False
    hints: list[str] = []
    for i, (verb, target) in enumerate(changes):
        words = acts.argv_for(
            root, verb, target, who
        )  # again: an order place depends on the changes before it
        code, answer = run(words)
        if code != 0:
            refused = {
                "index": i,
                "error": str((answer or {}).get("error") or "That could not be saved.")[:300],
            }
            break
        saved += 1
        changed = changed or (answer or {}).get("changed", True) is not False
        hint = (answer or {}).get("hint")
        if isinstance(hint, str) and hint and hint not in hints:
            hints.append(hint)
    return {
        "saved": saved,
        "of": len(changes),
        "revision": revision(root),
        "changed": changed,
        "refused": refused,
        "hints": hints,
    }


def runner(main, root_dir: str | None):
    """`run` for save(): one CLI command in this process, its printed JSON caught (only one answer may be printed)."""

    def run(words: list[str]) -> tuple[int, dict | None]:
        with capture.printed() as buf:  # this thread's prints only (ORCH-3839)
            code = main([*(["--dir", root_dir] if root_dir else []), *words, "--json"])
        try:
            answer = json.loads(buf.getvalue().strip().splitlines()[-1])
        except (ValueError, IndexError):
            answer = None
        return code, answer if isinstance(answer, dict) else None

    return run
