"""The Manager's jobs that need no AI (ORCH-4698): what each looks at and does is the part orch has already
(tend, the watchdog, an add-on's own command); here it only becomes a task with its own level.

- Alone: the part does it by itself where it always did (`did` puts that on the Manager's record), or the
  Manager's own look does, whoever comes first. Off, Tells me, Asks first: the part leaves it (`holds`), and
  the Manager says it or asks.
- A job that had a switch before keeps it: its switch on IS Alone (Task.own), so there is one truth, whichever
  page it is set on. While the Manager is off every part goes by its own switch, as before.
- An add-on names its jobs in its manifest ([[manager_task]], contracts/addon-manifest.md). The task exists
  only while that add-on is on."""

from __future__ import annotations

import contextlib
import json
import secrets
from functools import partial
from pathlib import Path

from orch import config, runs, tickets
from orch.errors import Refused

ADDON_TIMEOUT = 60
LINE_MAX = 200


def holds(root: Path, task: str) -> bool:
    """The Manager is on and this job is not on Alone: the part that would do it by itself leaves it."""
    from orch import managerrights, managerservice

    return managerservice.turned_on(root) and managerrights.level(root, task) != "alone"


def looser_when_off(root: Path) -> bool:
    """Turning the Manager off gives a part more rights: it goes by its own switch again, or its helper no
    longer counts under the limit a day."""
    low = bool(config.ready_low(root)) and holds(root, "low")
    return low or holds(root, "git") or holds(root, "account") or config.watchdog_on(root)


def did(root: Path, task: str, text: str, tid: str | None = None, why: str = "") -> None:
    """A part did its job by itself: on the Manager's record while the Manager is on. Never stops the part."""
    from orch import managerservice

    with contextlib.suppress(Exception):
        if not managerservice.is_on(root):
            return
        row = {"id": "m_" + secrets.token_hex(4), "task": task, "action": task, "why": why[:LINE_MAX]}
        if tid is not None:
            t = tickets.load(root, tid)
            row |= {"ticket": tid, "key": t.get("key") or "", "title": t.get("title") or ""}
        row |= {"text": text[:LINE_MAX], "how": "alone"}
        managerservice.note(root, {"why": "own", "task": task, "ok": True, "did": [row]})


# ---- helpers: the account question and the hung git --------------------------------------------------------


def _live(root: Path) -> list[tuple[dict, dict]]:
    """[(run record, ticket)] of the helpers at work; the chats a person sits in are left out."""
    from orch import runs_live

    out = []
    for rec in runs_live.records(root):
        if runs.snapshot(root, rec=rec).state != "alive":
            continue
        with contextlib.suppress(Refused, OSError, ValueError):
            t = tickets.load(root, rec["ticket"])
            if not tickets.is_hidden(t):
                out.append((rec, t))
    return out


def _asks_account(root: Path, rec: dict) -> bool:
    from orch import runs_live

    live = rec.get("mode") == "live" and not rec.get("closing")
    return live and runs_live.account_question(root, rec) is not None


def account_check(root: Path, now: float) -> list[tuple[str, str]]:
    return [
        (
            f"{t['id']}:account:{rec['run']}",
            f"{t.get('key')}: its helper waits at the question about accounts",
        )
        for rec, t in _live(root)
        if _asks_account(root, rec)
    ]


def _same_run(root: Path, t: dict, wish: dict) -> dict | None:
    """The run the wish is about, while it is still the ticket's: a yes never covers a later one."""
    rec = runs.read(root, t["id"])
    return rec if rec and wish.get("key") == f"{t['id']}:account:{rec['run']}" else None


def account_no(root: Path, t: dict, wish: dict) -> str | None:
    rec = _same_run(root, t, wish)
    if rec and runs.snapshot(root, rec=rec).state == "alive" and _asks_account(root, rec):
        return None
    return "its helper no longer waits at that question"


def account_do(root: Path, t: dict, wish: dict) -> str:
    from orch import runs_live

    rec = _same_run(root, t, wish)
    line = runs_live.answer_account(root, t["id"], rec["run"]) if rec else None
    if not line:
        raise Refused("The question is gone, or someone is answering it.")
    tickets.log(root, t["id"], line, runs_live.AUTOMATION_BY)
    return "Answered the account question of its helper"


def _old_git(rec: dict) -> list[dict]:
    from orch import runwatch, tend

    return tend._old_tool_git(rec, runwatch._ps_rows())


def git_check(root: Path, now: float) -> list[tuple[str, str]]:
    from orch import runwatch

    out = []
    for rec, t in _live(root):
        for g in _old_git(rec):
            span = runwatch.span(g["seconds"] or 0)
            out.append((f"{t['id']}:git:{g['pid']}", f"{t.get('key')}: a git step hangs for {span}"))
    return out


def _named(rec: dict, t: dict, wish: dict) -> list[dict]:
    """The hung git step the wish names (its process), if it still hangs: a yes never covers another one."""
    return [g for g in _old_git(rec) if wish.get("key") == f"{t['id']}:git:{g['pid']}"]


def git_no(root: Path, t: dict, wish: dict) -> str | None:
    rec = runs.read(root, t["id"])
    if rec and runs.snapshot(root, rec=rec).state == "alive" and _named(rec, t, wish):
        return None
    return "no git step of its helper hangs any more"


def git_do(root: Path, t: dict, wish: dict) -> str:
    from orch import tend

    rec = runs.read(root, t["id"])
    stopped = tend._stop_seen(_named(rec, t, wish), _old_git(rec)) if rec else []
    if not stopped:
        raise Refused("It ended by itself.")
    return f"Stopped a hung git step of its helper (running {', '.join(stopped)})"


def on_ticket(action: str, why: str):
    """The wish of a job whose findings are each about one ticket."""

    def want(root: Path, now: float, found: list[tuple[str, str]]) -> list[dict]:
        return [{"action": action, "ticket": k.split(":")[0], "key": k, "why": why} for k, _ in found]

    return want


# ---- To do runs low, without AI ----------------------------------------------------------------------------


def low_want(root: Path, now: float, found: list[tuple[str, str]]) -> list[dict] | None:
    """With workflow.ready_low set, the dispatcher's own order says which move; None: the AI decides."""
    from orch import dispatcher

    if not config.ready_low(root):
        return None
    why = found[0][1]
    return [{"action": "ready", "ticket": r["ticket"], "why": why} for r in dispatcher.next_up(root)]


# ---- the watchdog ------------------------------------------------------------------------------------------


def watchdog_check(root: Path, now: float) -> list[tuple[str, str]]:
    """What orch depends on and failed. On Alone the pass opens the ticket itself; else it only looks."""
    from orch import watchdog

    watchdog.run_pass(root)  # leaves it when the automation loop ran one a moment ago
    st = watchdog.load_state(root)
    return [(k, v["title"]) for k, v in {**st["problems"], **st["pending"]}.items() if v.get("title")]


def watchdog_want(root: Path, now: float, found: list[tuple[str, str]]) -> list[dict]:
    from orch import watchdog

    new = watchdog.load_state(root)["pending"]
    keys = "\n".join(new)  # a yes covers these, none that comes later
    if not new:
        return []
    key, first = next((k, str(v.get("title") or "")) for k, v in new.items())
    more = f" (and {len(new) - 1} more)" if len(new) > 1 else ""
    why = "Something orch depends on failed."
    return [{"action": "watchdog", "key": key, "keys": keys, "say": first[:120] + more, "why": why}]


def watchdog_no(root: Path, t: dict | None, wish: dict) -> str | None:
    from orch import watchdog

    return (
        None
        if wish.get("key") in watchdog.load_state(root)["pending"]
        else "the problem is gone or has its ticket"
    )


def watchdog_do(root: Path, t: dict | None, wish: dict) -> str:
    from orch import watchdog

    res = watchdog.open_pending(root, str(wish.get("keys") or "").split("\n"), yes=wish.get("yes") is True)
    if not res.get("ticket"):
        raise Refused("The problem is gone, or it is being looked at right now.")
    key = tickets.load(root, res["ticket"]).get("key") or res["ticket"]
    return f"{'Opened' if res['opened'] else 'Added it to'} ticket {key}" + (
        " with a helper on it" if res["started"] else ""
    )


# ---- the jobs of add-ons -----------------------------------------------------------------------------------


def _run(root: Path, name: str, args: list[str]) -> tuple[int, str]:
    from orch import selfcheck

    return selfcheck.run_orch([name, *args], root, ADDON_TIMEOUT)


def setting_on(root: Path, name: str, row: dict) -> bool:
    """The switch the job had before, read from its file: this workspace's settings, or the add-on's own for
    this computer. One that cannot be read is off."""
    s = row["setting"]
    if s["where"] == "workspace":
        return config.file_switch(root, *s["key"].split(".", 1), s["default"]) is True
    from orch import addons

    try:
        data = json.loads((addons.home(root) / name / "settings.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (Refused, OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get(s["key"], s["default"]) is True


def _set(root: Path, name: str, row: dict, on: bool, by: str) -> None:
    rc, said = _run(root, name, [*row["on" if on else "off"], "--by", by])
    if rc or setting_on(root, name, row) is not on:
        raise Refused(f"“{row['title']}” could not be changed. {' '.join(said.split())[:200]}".strip())


def _look(name: str, row: dict, root: Path, now: float) -> list[tuple[str, str]]:
    from orch import managerrights, watchdog

    # on Alone its own part does it at its next turn: that is nothing to find
    if "setting" in row and managerrights.level(root, f"{name}-{row['id']}") == "alone":
        return []
    rc, said = _run(root, name, row["look"])
    try:
        found = json.loads(said)["found"] if rc == 0 else None
        return [(str(f["key"])[:80], watchdog.plain(f["line"], LINE_MAX)) for f in found[:20]]
    except (ValueError, KeyError, TypeError):
        raise Refused(f"orch {name} {' '.join(row['look'])} gave no answer (exit {rc})") from None


def _want(name: str, row: dict, root: Path, now: float, found: list[tuple[str, str]]) -> list[dict]:
    return [
        {"action": "part", "part": f"{name}-{row['id']}", "key": k, "say": line, "why": row["does"]}
        for k, line in found
    ]


def part_no(root: Path, t: dict | None, wish: dict) -> str | None:
    """The last look says whether it still holds; the add-on's own command checks again when it does it."""
    from orch import managerservice

    if _addon_row(root, wish.get("part")) is None:
        return "this is turned off here"
    last = (managerservice._state(root).get("tasks") or {}).get(wish["part"]) or {}
    # while the first look is at work its findings are not saved yet
    if "keys" in last and not last.get("running") and wish.get("key") not in last["keys"]:
        return "it is no longer so"
    return None


def part_do(root: Path, t: dict | None, wish: dict) -> str:
    found = _addon_row(root, wish.get("part"))
    if found is None:
        raise Refused("This is turned off here.")
    name, row = found
    key = str(wish.get("key") or "")
    if not key or key.startswith("-"):  # it would be read as an option
        raise Refused("This cannot be done.")
    rc, said = _run(root, name, [*row["do"], key])
    line = " ".join(said.split())[:LINE_MAX]
    if rc:
        raise Refused(line or "It is no longer so.")
    return line or row["title"]


def _addon_rows(root: Path) -> list[tuple[str, dict]]:
    from orch import addons

    return [
        (n, r) for n, m in sorted(addons.active_manifests(root).items()) for r in m.get("manager_task") or []
    ]


def _addon_row(root: Path, tid: object) -> tuple[str, dict] | None:
    return next(((n, r) for n, r in _addon_rows(root) if f"{n}-{r['id']}" == tid), None)


def addon_tasks(root: Path) -> list:
    from orch import managerservice

    out = []
    for name, r in _addon_rows(root):
        out.append(
            managerservice.Task(
                f"{name}-{r['id']}",
                r["title"],
                r["every"],
                (),
                partial(_look, name, r),
                want=partial(_want, name, r) if "do" in r else None,
                own_words=True,
                does=r["does"],
                may=r.get("may", "tell"),
                job="part",
                levels=tuple(r["levels"]),
                own=partial(setting_on, name=name, row=r) if "setting" in r else None,
                set_own=partial(_set, name=name, row=r) if "setting" in r else None,
            )
        )
    return out
