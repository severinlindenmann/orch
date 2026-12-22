"""ORCH-4729: work no person started waits while the helper tool is missing or signed out.

A repeat, a message from another workspace, a phone text or a webhook used to start a helper that could only
fail, and in a new workspace nobody had checked the sign-in yet. Now such a start keeps its place in the line
helpers already wait in (runs_live._queue_for_slot: nothing that arrived is lost, whatever the ticket waits
for), the ticket says why in one line, and it goes on by itself once the tool is there and signed in.

- A person's own start is never held, and neither is a start on an API key or on a stored subscription of its
  own (it does not use the tool's sign-in here).
- Only a clear answer holds: missing (its program is nowhere) or signed out (its own status command said so).
  No readable answer, a tool with no sign-in check or a custom command starts as before.
- No check saved yet (a new workspace): the tool is asked once, at most health.TIMEOUT seconds; starts that
  come together wait for that one answer.
- Going on: every login check (health.check) and, once a minute while something is held, the automation host
  (`orch doctor soon`) look again (release).

No AI call anywhere.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from orch import adapters, health, procs, runs

MARK = "tool-hold"  # .orch/run/tool-hold: something is held; one stat a minute when nothing is
HELD = "tool_wait"  # on the kept start of a line item (runs_live.again): this one waits for the tool
MISSING = "Waits for the helper tool: {label} is not found on this computer"
OK, OUT, GONE, UNCLEAR = "ok", "signed_out", "missing", "unclear"


def _recipe(root: Path, agent: str | None) -> dict | None:
    """The sign-in check of the tool a start would use, or None (none chosen, a custom command, a tool that
    cannot tell)."""
    try:
        a = adapters.load(agent or adapters.chosen(root), root)
    except Exception:  # noqa: BLE001  no helper chosen or known: the start says so itself
        return None
    if a.get("from_settings"):  # the person's own command: orch does not know what it needs
        return None
    return next((r for r in health.helper_recipes() if r["helper"] == a["adapter"]), None)


def state(root: Path, agent: str | None = None, *, ask: bool = False) -> dict:
    """{"state": ok | signed_out | missing | unclear, "label", "line"}: the tool a start would use (agent,
    else the chosen one), from the last saved check. ask: with no saved answer the tool itself is asked."""
    r = _recipe(root, agent)
    if r is None:
        return {"state": UNCLEAR, "label": None, "line": None}
    label = r["label"]
    binary = adapters.find_binary(r["command"][0])
    if not binary and not health.may_ask():  # tests: which tools this computer has decides nothing
        return {"state": UNCLEAR, "label": label, "line": None}
    if not binary:
        return {"state": GONE, "label": label, "line": MISSING.format(label=label)}

    def saved() -> str | None:
        for x in (health.last(root) or {}).get("items") or []:
            if isinstance(x, dict) and x.get("helper") == r["helper"] and not x.get("conn"):
                return {"works": OK, "soon": OK, "renew": OUT}.get(str(x.get("state")), UNCLEAR)
        return None

    st = saved()
    if st is None and ask and health.may_ask():
        # only this one check: the full one runs in the background (health.soon) and writes the rest
        # whatever goes wrong while asking is no clear answer: the start goes as before, it is never lost
        with (
            contextlib.suppress(Exception),
            procs.file_lock(runs.run_dir(root) / "tool-ask.lock", wait=health.TIMEOUT + 2) as mine,
        ):
            if mine and saved() is None:
                health.check(root, only=r["name"], go_on=False)
            st = saved()
    line = health.SIGNIN_WAIT.format(label=label) if st == OUT else None
    return {"state": st or UNCLEAR, "label": label, "line": line}


def why(root: Path, by: str, agent: str | None = None, *, ask: bool = False) -> str | None:
    """Why a start by `by` waits for the tool right now, else None. Never for a person's own start (R8.6)."""
    from orch import brake

    return None if brake.is_person(by) else state(root, agent, ask=ask)["line"]


def item_why(root: Path, item: dict) -> str | None:
    """Why this place in the line waits for the tool now, else None (it waits for something else)."""
    s = item.get("start")
    if not isinstance(s, dict) or not s.get(HELD):
        return None
    return why(root, str(item.get("by") or ""), s.get("agent"))


def _held(root: Path) -> list[dict]:
    """The places in the line that a start took because of the tool, in the order they start."""
    from orch import runs_live

    out = []
    for tid, _ in runs_live.waiting_line(root):
        first = next((i for i in runs.undelivered(root, tid) if i.get("via") == "slots"), None)
        if first and isinstance(first.get("start"), dict) and first["start"].get(HELD):
            out.append(first)
    return out


def _mark(root: Path) -> Path:
    return runs.run_dir(root) / MARK


def note(root: Path) -> None:
    """Something is held: release() looks from now on."""
    with contextlib.suppress(OSError):
        _mark(root).touch()


def release(root: Path, *, look: bool = False) -> list[str]:
    """The tool works again (or its state is unclear): the held starts go, by the line's own rules (order,
    limits, pace). look: check the tool's sign-in now instead of trusting the saved answer. Returns the
    tickets started. Nothing held: one stat. Never raises."""
    try:
        if not _mark(root).exists():
            return []
        from orch import runs_live

        held = _held(root)
        if not held:
            _mark(root).unlink(missing_ok=True)
            if not _held(root):  # one that came between the look and the unlink keeps its mark
                return []
            note(root)
            held = _held(root)
        if look and health.may_ask():
            # each tool that holds something and is signed out, once: the chosen one or the start's own
            signed_out = {
                r["name"]
                for i in held
                if (r := _recipe(root, i["start"].get("agent")))
                and state(root, i["start"].get("agent"))["state"] == OUT
            }
            for name in sorted(signed_out):
                health.check(root, only=name, go_on=False)
        if all(item_why(root, i) for i in held):
            return []
        return runs_live.start_waiting(root)  # the mark stays until the line is empty: the pace lets one go
    except Exception as e:  # noqa: BLE001  a check never fails on this; the next one tries again
        from orch import diag

        with contextlib.suppress(Exception):
            diag.log("toolhold.release_failed", "warn", root=root, error=e.__class__.__name__)
        return []
