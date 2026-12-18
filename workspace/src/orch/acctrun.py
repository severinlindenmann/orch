"""One helper on one stored subscription, the computer's login untouched (ORCH-4396).

A before-start answer (contracts/before-start.schema.json) may name subscriptions in order: {"account"
(label), "slot" (the account switcher's number now), "key" (a stable id, never an address)}. The helper
tool's adapter says how to run one process on such an account (`account_runner`: the switcher's program, a
probe and the arguments put in front of the tool's own). pick() tries the probe for each in order and returns
the first that opens; the run record keeps it (`subscription`), and runs.plan() wraps every process of that
run with it (each step of a one-step run, a live session, a resume), so a run never moves to another account
on its own.

Only labels, numbers and the stable id are kept: never an address, a key or a login.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from orch import adapters

PROBE_SECONDS = 4.0  # each account's probe; at most three are tried (the answer names at most three)
PROBES_SECONDS = 8.0  # all probes of one start together: the start never waits longer for them
_KEY = re.compile(r"[A-Za-z0-9_-]{4,64}")
_LABEL_MAX = 64


def clean(subs: object) -> list[dict]:
    """The answer's `subscriptions`, checked: at most three, each with a label, a number and a stable id."""
    out: list[dict] = []
    for s in subs if isinstance(subs, list) else []:
        if not isinstance(s, dict):
            continue
        label = str(s.get("account") or "").strip()[:_LABEL_MAX]
        slot = s.get("slot")
        key = s.get("key")
        if (
            label
            and isinstance(slot, int)
            and not isinstance(slot, bool)
            and 1 <= slot <= 999
            and isinstance(key, str)
            and _KEY.fullmatch(key)
            and all(x["key"] != key for x in out)
        ):
            out.append({"account": label, "slot": slot, "key": key})
        if len(out) == 3:
            break
    return out


def runner(name: str, root: Path | None = None) -> dict | None:
    """The tool's account_runner with the switcher's program found here, or None (not declared, another
    system, the program missing)."""
    try:
        r = adapters.load(name, root).get("account_runner")
    except Exception:
        return None
    if not isinstance(r, dict):
        return None
    systems = r.get("os")
    if isinstance(systems, list) and systems and os.name not in systems:
        return None
    program = shutil.which(str(r.get("binary") or ""))
    if not program:
        return None
    return {**r, "program": program}


def _fill(items: list[str], slot: int) -> list[str]:
    return [str(slot) if i == "{slot}" else i for i in items]


def _probe(r: dict, slot: int, timeout: float = PROBE_SECONDS) -> tuple[bool, str]:
    """(opens, why not in plain words). Output is not kept: it may name the account's address."""
    try:
        p = subprocess.run(
            [r["program"], *_fill(r["probe"], slot)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "it did not answer in time"
    except OSError:
        return False, "the account switcher could not be started"
    return (True, "") if p.returncode == 0 else (False, "the account switcher could not open it")


def pick(
    name: str,
    subs: list[dict],
    root: Path | None = None,
    previous: dict | None = None,
    probe: Callable[[dict, int], tuple[bool, str]] | None = None,
) -> tuple[dict | None, list[str]]:
    """The first of `subs` whose probe opens, and notes for the ones passed over. `previous`: the subscription
    the ticket's last run used; when it is among `subs` it is tried first (a resumed conversation stays on its
    account). None when the tool has no runner here or none opens: the start goes on as usual."""
    subs = clean(subs)
    if not subs:
        return None, []
    r = runner(name, root)
    if r is None:
        return None, [f"{subs[0]['account']} has room, but this helper tool cannot run on it alone here."]
    if isinstance(previous, dict) and previous.get("key"):
        subs.sort(key=lambda s: s["key"] != previous["key"])  # stable: the rest keep the answer's order
    end = time.monotonic() + PROBES_SECONDS
    probe = probe or (lambda rr, slot: _probe(rr, slot, min(PROBE_SECONDS, max(0.0, end - time.monotonic()))))
    notes: list[str] = []
    for s in subs:
        if time.monotonic() >= end:
            notes.append(f"Could not start on {s['account']}: no time was left to try it.")
            continue
        ok, why = probe(r, s["slot"])
        if ok:
            return s, notes
        notes.append(f"Could not start on {s['account']}: {why}.")
    notes.append("The helper starts on the computer's own login.")
    return None, notes


def wrap(argv: list[str], sub: dict | None, name: str, root: Path | None = None) -> list[str]:
    """argv run on the subscription of the run record (`sub`): the runner's arguments before the tool's own,
    its program name dropped. Unchanged without a subscription or a runner (never fails a start)."""
    if not sub or not argv:
        return argv
    subs = clean([sub])
    r = runner(name, root) if subs else None
    if r is None:
        return argv
    return [r["program"], *_fill(r["run"], subs[0]["slot"]), *argv[1:]]


def start_line(sub: dict) -> str:
    return f"Runs on {sub['account']} for this helper only; the computer's login stays as it is."
