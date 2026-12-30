"""Settings > Spare computers (ORCH-6409): what `python -m orch.spare` did, as clicks.

The page reads GET /api/spare (the owner's session only) and writes through the ops below. A write runs
`orch.spare` itself in its own process with the signed-in person's one-time grant, so the rule of the core
stays the only one: a computer or a sign-in is never chosen by a helper.
"""

from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# these two only take something away; the three others need the person's grant (actions.PERSON_GRANT_OPS)
GRANT_OPS = frozenset({"spare.add", "spare.use", "spare.on"})


def _asked(c: dict, computers: list[dict]) -> dict:
    """What the page shows about one computer, asked over ssh now. `swap`: its address cannot be reached but its
    short name can, so the two were typed into each other's field; the page offers the swap, a person clicks it."""
    from orch import spare

    seen = spare.look(c)
    free, line = spare.room_line(c, seen)
    row = {"room": free, "line": line, "reached": bool(seen.get("ok")), "help": seen.get("help")}
    if row["help"] and c["name"] != c["ssh"] and spare.NAME_RE.match(c["ssh"]):
        others = [x for x in computers if x["name"] != c["name"]]
        # never over another entry
        taken = any(x["name"] == c["ssh"] or x["ssh"] == c["name"] for x in others)
        row["swap"] = not taken and spare.answers(c["name"])
    return row


def status(root: Path, check: bool = False) -> dict:
    """The list, the choice and what there is to choose from. `check`: also ask each computer for room (ssh)."""
    from orch import dispatcher, keystore, spare, spare_auto, worktrees

    computers, notes = spare.load()
    rows = [dict(c) for c in computers]
    if check and computers:  # beside each other: one that is off must not make the others wait
        with ThreadPoolExecutor(max_workers=len(computers)) as pool:
            for row, asked in zip(rows, pool.map(lambda c: _asked(c, computers), computers), strict=True):
                row.update(asked)
    try:
        keys = [
            k["name"]
            for k in keystore.list_keys(root)
            if k.get("type") == "token" and k.get("state") != "shadowed"
        ]
    except Exception:  # noqa: BLE001  a key store that cannot be read: nothing to choose, the list still shows
        keys, notes = [], [*notes, "The key store could not be read."]
    accounts = sorted({str(a["account"]) for a in dispatcher.budget_accounts(root) if a.get("account")})
    return {
        "computers": rows,
        "notes": notes,
        "chosen": spare_auto.saved(root),
        "keys": keys,
        "accounts": accounts,
        "projects": worktrees.several_projects(root),
    }


def words(op: str, args: dict, bad: type[Exception]) -> list[str]:
    """The words after `python -m orch.spare`. Plain checks of the shape only; the core judges the values.
    Every value is one word after `--` or `--x=`, so none can turn into an option."""
    fields = {
        "spare.add": ("name", "ssh", "sessions"),
        "spare.remove": ("name",),
        "spare.use": ("key", "account", "project", "base"),
    }.get(op, ())
    extra = sorted(set(args) - set(fields))
    if extra:
        raise bad(f"Not allowed here: {', '.join(extra)}.")

    def text(k: str, what: str, needed: bool = True) -> str:
        v = args.get(k)
        v = v.strip() if isinstance(v, str) else ""
        if (needed and not v) or len(v) > 100 or not v.isprintable():
            raise bad(what)
        return v

    if op == "spare.add":
        name = text("name", "Give the computer a short name.")
        host = text("ssh", "Give its address as ssh knows it.")
        n = args.get("sessions")
        if type(n) is not int or not 1 <= n <= 20:
            raise bad("Sessions at once is a number from 1 to 20.")
        return ["add", f"--sessions={n}", "--", name, host]
    if op == "spare.remove":
        return ["remove", "--", text("name", "Which computer?")]
    if op == "spare.use":
        key = text("key", "Choose a sign-in.")
        account = text("account", "Choose an account.")
        more = [f"--{k}={v}" for k in ("project", "base") if (v := text(k, f"Check the {k}.", needed=False))]
        return ["use", *more, "--", key, account]
    return ["use", "--on" if op == "spare.on" else "--off"]


def argv(tail: list[str]) -> list[str]:
    return [sys.executable, "-I", "-P", "-m", "orch.spare", *tail]


def refusal(r: subprocess.CompletedProcess) -> str:
    """orch.spare's own sentence for why not."""
    lines = [x for x in (r.stderr or "").splitlines() if x.startswith("spare: ")]
    return (lines[-1].removeprefix("spare: ") if lines else "That did not work.")[:300]
