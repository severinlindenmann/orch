"""A helper's start: the plan, the start itself and the wrapper around the agent's program (ORCH-4934,
moved out of runs.py). What the agent is told is in runs_prompt.py. Callers keep saying runs.start and
friends: runs.py imports every name of this module.

What runs.py owns, what runs_prompt.py owns, and what tests replace on runs, is asked as `runs.<name>`.
`runs` is imported at the bottom: runs.py imports from here as its last step, so either module can be
imported first."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from orch import (
    adapters,
    brake,
    config,
    crashstop,
    diag,
    history,
    holders,
    launchenv,
    people,
    procs,
    sandbox,
    sessionmode,
    startrule,
    tickets,
)
from orch.lazy import lazy

startnote = lazy("orch.startnote")  # only a start reads it: `orch check add` loads this module too

# ---------------------------------------------------------------- the plan


def plan(
    root: Path,
    tid: str,
    *,
    fresh: bool = False,
    mode: str = "oneshot",
    allow: list[str] | None = None,
    prompt: str | None = None,
    agent: str | None = None,
    items: list[dict] | None = None,
    hooks_file: str | None = None,
    model_hint: str | None = None,
    prepare: bool = False,
    tell: bool = True,
) -> dict:
    """Resume or fresh, decided here once: resume only when the adapter can, this ticket has a session for
    this agent on this machine, and --fresh is not set. prepare: a prepare-only run (always fresh, the small
    model unless a person chose one, the prepare instructions)."""
    from orch import workrules

    workrules.refresh(root)  # ORCH-4724: a hand edit of the workspace's rules reaches this start
    ticket = tickets.load(root, tid)
    if ticket.get("general") is True:
        from orch import chat

        chat.cut_session(root, tid)  # 04:00: a session of an earlier Chat day is not resumed
        ticket = tickets.load(root, tid)
    name = agent or adapters.chosen(root)
    a = adapters.load(name, root)
    # ORCH-818: the Manager, Empty and Chat helper start in the mode chosen for their kind (sessionmode.py);
    # every other ticket in the workspace setting (None)
    perm = sessionmode.for_ticket(root, ticket)
    perm = sessionmode.tool_mode(name, perm, root) if perm else None
    person = adapters.person_for(name, root, perm)  # the person's own tool config, read once for this start
    adapters.check_start_folder(name, root)
    items = runs.undelivered(root, tid) if items is None else items
    # ORCH-4696: the Manager's chat starts from its memory page, never from the long conversation it had
    fresh = fresh or prepare or ticket.get("manager") is True
    sid = None if fresh else tickets.sessions_for(root, tid, ticket, name, runs.host())
    cold_note = None
    folder = runs.workdir_for(root, runs.read(root, tid), tid)
    if a["from_settings"] and (why := config.agent_copy_refused(root, name, folder)):  # ORCH-6495
        raise runs.Refused(why)
    subscription = (
        startnote.trusted(root, tid, runs.read(root, tid)).get("subscription") if not prepare else None
    )
    if sid:
        from orch import acctrun

        # ORCH-5417: looked for where this run's account keeps its conversations, not only the usual place
        if acctrun.transcript_exists(name, subscription, sid, root, folder) is False:
            if subscription and adapters.transcript_exists(name, sid, root, folder=folder) is not False:
                cold_note = (
                    "Started fresh from the ticket: the earlier conversation is not kept on "
                    f"{subscription.get('account')}."
                )
            sid = None  # the tool never saved that conversation: resuming it can only fail, start fresh
    # the Chat keeps its conversation: a fresh start there is the person's choice (ORCH-147)
    if sid and tickets.hidden_kind(ticket) is None:
        cold_note = _session_over(root, name, sid, folder, tickets.session_row(ticket, name, runs.host()))
        sid = None if cold_note else sid
    if sid and tickets.hidden_kind(ticket) is None and _long_and_cold(root, name, sid, folder):
        sid = None  # ORCH-149: its cache is gone, re-reading the long conversation costs more than the ticket
        cold_note = (
            "Started fresh from the ticket: the earlier conversation is long and was idle for over "
            f"{config.live_idle_minutes(root)} minutes, so its cache is gone."
        )
    model = None
    if a.get("model_args") and ticket.get("general") is True and not prepare:
        from orch import (
            chatlist,
        )  # ORCH-4588: the model the newest Chat message asked for (None: the tool's own)

        with contextlib.suppress(Exception):
            model = chatlist.next_model(root)
    elif a.get("model_args") and ticket.get("general") is not True:  # Chat keeps the tool's own setting
        if prepare:
            from orch import modelpick

            chosen = modelpick.chosen(ticket) if modelpick.by_person(ticket) else None
            model = (chosen or {}).get("name") or runs.PREPARE_MODEL  # orch's pick for the work: at Start
        else:
            # a person's choice, else an add-on's answer for this start (startask), else orch's pick
            model = model_hint or tickets.pick_model(root, tid, "orch")
    # a one-shot run streams its steps into its log (Focus shows them; the log is never empty until the end)
    v = {
        "model": model,
        "allow": adapters.allow_patterns(allow),
        "session": sid,
        "orch_hooks_file": hooks_file,
        "stream": mode == "oneshot",
        "person": person,
        "permissions": perm,
        "workdir": str(runs.workdir_for(root, runs.read(root, tid), tid)),
    }
    perm_note = adapters.permission_note(name, root, perm, person)
    # ORCH-4460: the helper hears it too; it saw only a printer or a picture tool fail, with no reason
    limits = f"\n\n{perm_note} {REACH_ASK}" if perm_note and prompt is None else ""
    argv = None
    resumed = False
    if sid and a["capabilities"]["resume"]:
        since = next(
            (
                s.get("last_used")
                for s in ticket.get("sessions") or []
                if s.get("agent") == name and s.get("host") == runs.host()
            ),
            None,
        )
        v["prompt"] = (
            prompt if prompt is not None else runs.resume_prompt(ticket, items, since, name, root) + limits
        )
        argv = adapters.render(name, "resume", mode, v, root)
        resumed = argv is not None
    new_session = None
    if not resumed:
        sid = None
        new_session = str(uuid.uuid4()) if a["capabilities"]["choose_session_id"] else None
        text = prompt
        if text is None:
            if ticket.get("general") is True:
                from orch import chat

                text = chat.helper_prompt(
                    root,
                    ticket,
                    items,
                    runs._items_text(items, root, tid) if items else "",
                    words=mode == "live" and adapters.live_words(name, root),
                )
            elif ticket.get("manager") is True:
                from orch import manager

                text = manager.prompt(root, ticket, runs._items_text(items, root, tid) if items else "")
            elif tickets.hidden_kind(ticket) == "empty":
                from orch import sessions

                text = sessions.empty_prompt(ticket, runs._items_text(items, root, tid) if items else "")
            elif tickets.hidden_kind(ticket) == tickets.SPACE_LEAD:
                from orch import spacelead

                text = spacelead.prompt(root, ticket, runs._items_text(items, root, tid) if items else "")
            elif prepare:
                text = runs.prepare_prompt(ticket, items, root)
            else:
                text = runs.fresh_prompt(ticket, items, root, name)
            if not (a.get("files") or {}).get("instructions_link"):  # this agent does not read the local file
                from orch import harness

                block = harness.start_text(root)
                if block:
                    room = 6000 + len(workrules.text(root))  # the rules take nothing from orch's own part
                    text = f"{block[:room]}\n\n{text}"
            text += limits
        v.update(prompt=text, new_session=new_session)
        argv = adapters.render(name, "fresh", mode, v, root)
        if argv is None:
            raise runs.Refused(f"'{name}' cannot run in {mode} mode here.")
    if tell and prompt is None:  # tell=False: the text is only shown (`orch run argv`)
        from orch import spacebrief

        spacebrief.remember(root, ticket, name, sid if resumed else new_session)
    argv = store_access(argv, name, root, runs.workdir_for(root, runs.read(root, tid), tid), tid)
    argv = space_access(argv, name, root, runs.workdir_for(root, runs.read(root, tid), tid), tid)
    # ORCH-4405: the workspace's MCP server list (workspace + admin) goes to whichever tool runs
    from orch import mcplist

    claim = runs.read(root, tid) or {}
    argv, mcp_note = mcplist.hand_over(root, name, argv, claim.get("run") or tid, folder=folder)
    binary = (a.get("detect") or {}).get("binary")
    if (
        argv and binary and argv[0] == binary and not shutil.which(binary)
    ):  # not on the PATH of a clean start: use where it really is
        argv = [adapters.find_binary(binary) or binary, *argv[1:]]
    if subscription:  # ORCH-4396: every process of this run on the subscription it started on
        from orch import acctrun

        argv = acctrun.wrap(argv, subscription, name, root)
    return {
        "agent": name,
        "adapter": a["adapter"],
        "mode": mode,
        "resumed": resumed,
        "session": sid if resumed else new_session,
        "tmux": None,
        "argv": argv,
        "model": model,
        "stdin": v["prompt"] if a["prompt_via"] == "stdin" and mode == "oneshot" else None,
        "prompt": v["prompt"],
        "item_ids": [i["id"] for i in items],
        "fresh_why": cold_note,
        "note": " ".join(n for n in (cold_note, perm_note, mcp_note) if n) or None,
        "mcp_note": mcp_note,
        "permission_note": perm_note,
        "permissions": perm or config.permissions(root),
    }


def keep_subscription(root: Path, tid: str, run: str, subscription: dict | None, by: str) -> None:
    """ORCH-4396: the subscription this run started on, on its record before the first process (plan() wraps
    every process of the run with it). A new run's record starts without one. Label, number, stable id."""
    if not subscription:
        return
    runs.set_process_fields(root, tid, run, subscription=subscription)
    from orch import acctrun

    with contextlib.suppress(Exception):
        tickets.log(root, tid, acctrun.start_line(subscription), by)


REACH_ASK = (
    "When a step fails because of this, do not try it again and do not work around it: say so on the ticket "
    "with orch ask, and go on with the other steps."
)


def _session_over(root: Path, name: str, sid: str, folder: Path, row: dict) -> str | None:
    """ORCH-4721: why the saved conversation is not continued, else None: its ticket was finished since, or
    nobody used it for a day. A person's own pick of a conversation (row["picked"]) always goes on."""
    if row.get("picked"):
        return None
    if row.get("ended"):
        return "Started fresh from the ticket: the earlier session ended when the ticket was finished."
    used = []
    with contextlib.suppress(KeyError, TypeError, ValueError):
        used.append(runs._parse(row["last_used"]))
    with contextlib.suppress(OSError, AttributeError):  # no file known: only the time on the ticket
        used.append(adapters.transcript_path(name, sid, root, folder=folder).stat().st_mtime)
    if used and time.time() - max(used) > SESSION_IDLE_MAX:
        return "Started fresh from the ticket: the earlier conversation was idle for over a day."
    return None


SESSION_IDLE_MAX = 24 * 3600  # ORCH-4721: a conversation idle this long is over
LONG_CONVERSATION_BYTES = 2_000_000  # a saved conversation this big is long: well over 100k tokens


def _long_and_cold(root: Path, name: str, sid: str, folder: Path) -> bool:
    """ORCH-149: the saved conversation is long and nothing wrote to it for longer than the idle limit
    (workspace.live_idle_minutes, an hour): the tool's prompt cache is gone, so resuming it would re-read
    all of it at full price while a fresh start reads only the ticket. A short or recent one is resumed.
    A helper the watcher found stuck is started fresh anyway (tend). Unknown size or time: resume."""
    f = adapters.transcript_path(name, sid, root, folder=folder)
    try:
        st = f.stat() if f is not None else None
    except OSError:
        return False
    if st is None or st.st_size < LONG_CONVERSATION_BYTES:
        return False
    return time.time() - st.st_mtime > config.live_idle_minutes(root) * 60


def store_access(
    argv: list[str] | None, name: str, root: Path, work: Path, tid: str | None = None
) -> list[str] | None:
    """A tool sandboxed to its working folder (a built-in adapter's `store_args`) cannot reach the workspace's
    store from a separate copy, so every `orch` write of the agent would fail: `--add-dir <root>/.orch` goes
    into the argv, nothing else (never the whole workspace, never the orch home). Only when `work` is a copy
    orch made; the store must be a real folder inside the root (a link would hand out its target); the word
    it follows is looked for only in the leading words (before `--`, where the prompt starts).
    ORCH-3008: a run of ticket `tid` that works in a several-projects workspace gets `--add-dir` of the
    ticket's own copy folder instead (`dir_args`, else where `store_args` puts it), so the copies it makes
    there later are written without a question."""
    from orch import worktrees

    if not argv:
        return argv
    a = adapters.load(name, root)
    if a["adapter"] not in adapters.builtin_names():
        return argv
    try:
        if tid and Path(work).resolve() == Path(root).resolve():
            # ORCH-3008: a run in a several-projects workspace works in the workspace folder; its project
            # copies are made later in the ticket's copy folder, which the tool may write without asking
            da = a.get("dir_args") or {}
            if da.get("args") != ["--add-dir", "{dir}"]:
                da = {**(a.get("store_args") or {}), "args": ["--add-dir", "{dir}"]}
            group = worktrees.group_for(Path(root), tid)
            return _add_dir(argv, da["after"], group) if group is not None and da.get("after") else argv
    except (OSError, ValueError):
        return argv
    sa = a.get("store_args")
    if not sa or sa.get("args") != ["--add-dir", "{store}"]:
        return argv
    try:
        if not worktrees.is_orch_copy(Path(work)):
            return argv
        store = Path(root) / ".orch"
        real = store.resolve(strict=True)
        if store.is_symlink() or not real.is_dir():
            return argv
        real.relative_to(Path(root).resolve())
    except (OSError, ValueError):
        return argv
    return _add_dir(argv, sa["after"], real)


def space_access(argv: list[str] | None, name: str, root: Path, work: Path, tid: str) -> list[str] | None:
    """A run in a separate copy of the workspace reads its space's folder outside that copy: `--add-dir` of
    that one folder for a built-in tool (issue 7511, step 2)."""
    from orch import spacefolder

    if not argv:
        return argv
    a = adapters.load(name, root)
    after = (a.get("dir_args") or a.get("store_args") or {}).get("after")
    if a["adapter"] not in adapters.builtin_names() or not after:
        return argv
    try:
        if Path(work).resolve() == Path(root).resolve():
            return argv
    except OSError:
        return argv
    folder = spacefolder.of_ticket(root, tid)
    return argv if folder is None else _add_dir(argv, after, folder)


def _add_dir(argv: list[str], after: str, folder: Path) -> list[str]:
    head = argv[: argv.index("--")] if "--" in argv else argv
    if after not in head[:4]:
        return argv
    i = head.index(after) + 1
    return [*argv[:i], "--add-dir", str(folder), *argv[i:]]


# ---------------------------------------------------------------- start


def _addon_waits(root: Path, tid: str, by: str, w, notes: list[str], over_limit, addons_win, queue) -> None:
    """What an add-on's wait (startask.Wait) does to this start: refused or held and put in line, else (a
    person's own start, an over_limit start) one note and the start goes on (see _ask_addons)."""
    from orch import runs_live, startask

    if addons_win:  # ORCH-4226: Usage and Monitor win over a send from a space; nothing is held
        refused = runs.Refused(f"No helper sent: {w.why}")
        refused.held = w.why  # it passes by itself: who asked may ask again (inbox_start)
        raise refused from None
    if brake.is_person(by) or over_limit:
        notes.append(f"Started anyway: {w.why}")
        return
    if queue is None:
        startask.hold(root, tid, w)
        raise runs.Refused(f"Not started: {w.why}") from None
    queue()  # first: a closed ticket is refused here and never set to Waiting
    startask.hold(root, tid, w)
    raise runs.Busy(
        f"{runs_live.ref(root, tid)} waits in line: {w.why.rstrip('.')}. "
        "It starts by itself when that passes.",
        {"pending": True, "held": w.why, "hold": w.name},
    ) from None


def _ask_addons(
    root: Path,
    tid: str,
    by: str,
    mode: str | None,
    name: str,
    given: bool,
    notes: list[str],
    over_limit: bool = False,
    picked: dict | None = None,
    addons_win: bool = False,
    queue=None,
) -> tuple[str, str | None, str | None]:
    """Ask the add-ons with `before_start` (contracts/before-start.schema.json). Returns the tool, the
    model hint for this start and the add-on that gave it. A wait answer holds an automatic start (the ticket
    shows why) and `queue()` puts it in line like a start that finds no free place (ORCH-4807: it was
    forgotten); it is only a note for a person's own start and for an over_limit start (a red develop never
    waits, ORCH-699). No such add-on: (name, None, None), nothing called. `picked` gets the credit an answer
    named (its account label and key-store name), for a start on that credit, and `tells` (startask.began)."""
    from orch import startask

    picked = picked if picked is not None else {}

    try:
        out, said = startask.ask(root, tid, by, mode, name, given)
    except startask.Wait as w:
        _addon_waits(root, tid, by, w, notes, over_limit, addons_win, queue)
        return name, None, None
    notes += said
    if out.get("tells"):
        picked["tells"] = out["tells"]
    if out.get("agent"):
        adapters.load(out["agent"], root)
        name = out["agent"]
    if out.get("key") and out.get("account"):  # Usage picked a credit for this start (e.g. a model gateway)
        picked.update(account=out["account"], key=out["key"], why=out.get("why") or "", by=out["key_by"])
    elif out.get("subscriptions"):  # ORCH-4396: this helper alone on a stored subscription (acctrun)
        picked["subscriptions"] = out["subscriptions"]
    return name, out.get("model"), out.get("model_by")


def refuse_if_held(root: Path, tid: str, take_over: bool = False) -> str | None:
    """ORCH-2510: an agent session outside orch's runs works this ticket (holders.py): no helper starts next
    to it (Start on the dashboard, automation, an answer that wakes the helper), unless the start says to take
    it over. orch's own run on the ticket is not this: a start then gives that run the message.
    ORCH-3412: the refusal carries `extra["held"]` (holders.held: who, last write, quiet) so a page can offer
    Take over; a session whose process is gone no longer holds the ticket, and the start gets one line saying
    it ended (returned, for the start's notes) and its note is dropped."""
    cur = runs.read(root, tid)
    if cur and runs.state(cur) == "alive":
        return None  # orch's own helper gets the message; nothing about outside sessions to say
    gone = holders.ended(root, tid)
    if gone is not None:
        holders.forget(root, tid)
        return holders.ended_line(gone) + "."
    if take_over:
        return None
    h = holders.holder(root, tid)
    if h is None:
        return None
    ref = runs._ref(tickets.load(root, tid), tid)
    e = runs.Refused(
        f"No helper started: {holders.line(h)}. Tell that session, or start a helper anyway: "
        f"orch run start {ref} --take-over"
    )
    e.extra = {"held": holders.held(h)}
    raise e


def _helper_at_work(root: Path, tid: str, take_over: bool) -> bool:
    """A helper holds the ticket now (claim() would queue the message for it instead of starting one)."""
    cur = runs.read(root, tid)
    if not cur:
        return False
    st = runs.state(cur)
    return st == "alive" or (st == "maybe-stale" and not take_over)


def _wait_for_tool(
    root: Path, tid: str, by: str, name: str, text: str | None, priority: str, mode: str,
    agent: str | None, fresh: bool, allow: list[str] | None, model: str | None = None,
    take_over: bool = False,
    retry_of: str | None = None,
) -> None:  # fmt: skip
    """ORCH-4729: a start no person made waits in line while its helper tool is missing or signed out
    (toolhold.py): raises Busy with the reason, and the ticket says it once. Else nothing happens."""
    from orch import runs_live, toolhold

    why = toolhold.why(root, by, name, ask=True)
    if not why:
        return
    said = any(i.get("via") == "slots" for i in runs.undelivered(root, tid))
    runs_live._queue_for_slot(
        root, tid, by, text or f"{by} asked for more work on this ticket.", priority,
        start={
            **runs_live.again(mode, agent, fresh, allow, model=model, take_over=take_over, retry_of=retry_of),
            toolhold.HELD: True,
        },
    )  # fmt: skip
    toolhold.note(root)
    if not said:
        with contextlib.suppress(Exception):
            tickets.log(root, tid, f"No helper started: {why}. It starts by itself after that.", "orch")
    raise runs.Busy(
        f"{runs_live.ref(root, tid)} waits in line: {why}. It starts by itself when that passes.",
        {"pending": True, "held": why},
    )


def _credit_allowed(root: Path, tid: str, by: str, name: str, credit: dict) -> None:
    """A start on an API key: the add-ons with `before_start` may only refuse it (the credit was removed,
    ended or has nothing left); their tool, model or account answer is not used and the ticket is not held."""
    from orch import startask

    try:
        startask.ask(root, tid, by, "oneshot", name, True, credit=credit)
    except startask.Wait as w:
        raise runs.Refused(f"Not started on {credit['account']}: {w.why}") from None


NO_LIVE = ("windows", "no-tmux", "agent", "api-key", "retry", "scheduled", "asked", "prepare")


def no_live_reason(
    a: dict,
    live_ok: bool,
    *,
    credit: bool = False,
    asked: str | None = None,
    by: str = "",
    prepare: bool = False,
) -> str:
    """Why a run works one step at a time with no terminal (one of NO_LIVE, contracts/run.schema.json): the
    machine first (Windows has no tmux; tmux is not installed), then the tool, then the start's own choice."""
    from orch import runs_live

    if prepare:
        return "prepare"
    if credit:
        return "api-key"
    if asked == "oneshot":
        return "scheduled" if by == runs_live.AUTOMATION_BY else "asked"
    if live_ok:
        return "retry"  # the machine and the tool could: a live session did not take the last input
    if os.name == "nt":
        return "windows"
    if not (a.get("live") and a["capabilities"].get("interactive_tmux")):
        return "agent"
    return "no-tmux"


def start(
    root: Path,
    tid: str,
    by: str,
    *,
    fresh: bool = False,
    take_over: bool = False,
    allow: list[str] | None = None,
    mode: str | None = None,
    text: str | None = None,
    agent: str | None = None,
    priority: str = "normal",
    credit: dict | None = None,
    over_limit: bool = False,
    prepare: bool = False,
    _prepare: bool = False,
    model: str | None = None,
    _retry_of: str | None = None,
    addons_win: bool = False,
    signin_first: bool = False,
) -> dict:
    """Start (or continue) the agent on a ticket. mode None = live in tmux when the agent and the machine can,
    else one turn at a time (oneshot). agent: a registry name for this run instead of [workspace] agent.
    credit: run on an API key ({"account", "key", "why"}, keystart.py): one step at a time (a model gateway
    with its own token may run live, ORCH-4376), the key given only to the helper, the reason and the spend
    on the ticket.
    over_limit: start even when the helper limit is reached (a red develop must not wait, ORCH-699).
    The Chat always starts that way (ORCH-4785): a person waits there for an answer.
    model: orch's model for this start (the security review helper: opus, ORCH-2950); an add-on's answer
    does not change it, a person's choice on the ticket still wins.
    prepare: only prepare the ticket (Save without starting, ORCH-738); see start_prepare.
    addons_win: an add-on's wait (Usage, Monitor) refuses also a person's start (`orch space send`,
    ORCH-4226).
    signin_first: refuse the start while the helper tool is signed out (`orch run start`, ORCH-4887)."""
    from orch import runs_live, service_guard, startask, worktrees

    service_guard.work(root)  # ORCH-5296: before anything is planned, queued or spawned
    if prepare and not _prepare:
        return start_prepare(root, tid, by, agent=agent)
    tickets.load(root, tid)  # an unknown ticket is refused before anything is planned or spawned
    if tickets.is_manager(root, tid):  # ORCH-4696: every way its chat starts is under the day's limit
        from orch import manager

        manager.before_start(root, tid, by, agent)
    over_limit = over_limit or tickets.is_general(root, tid)
    from orch import phone_first  # loaded only by a start (ORCH-2929)

    # ORCH-6910: asked before anything is claimed: a claim ends "no helper has worked it yet"
    # It takes no new place; an add-on's wait (Usage, Monitor) still holds it, unlike over_limit.
    phone = not _prepare and not over_limit and phone_first.waiting(root, tid) and phone_first.room(root)
    # ORCH-1161: the Start work tick, at the moment of starting (ORCH-6253: under every path's own question)
    may = startrule.ask("start", None, sender=lambda: people.start_allowed(root, tid, by))
    if not may:
        raise runs.Refused(f"No helper started: {may.why}. Someone who may start work can start it.")
    sandbox.check_start(root, tid)  # ORCH-4379: `required`, and this computer cannot limit helpers
    # R8.6: paused, or over the daily cap, for an automatic start; counted below once it really began (#1293)
    brake.check_start(root, tid, by, count=False)
    if by in runs_live.MANAGED:
        runs_live.refuse_managed(root, tid, by)
    if not runs._helper_at_work(root, tid, take_over):  # one still at work only gets the message
        runs_live.refuse_closed(root, tid)
    gone = refuse_if_held(root, tid, take_over)  # ORCH-2510: no second helper next to a live outside session
    if by not in (
        runs_live.AUTOMATION_BY,
        runs_live.MANAGER_BY,
    ):  # an explicit start (any caller) ends a person's stop hold
        runs_live.clear_held(root, tid)
    if not _prepare:
        from orch import restartcut

        restartcut.tell(root, tid)  # ORCH-6868
    worktrees.schedule_sweep(root)  # B12: copies nobody needs, in a detached run; never waits, never raises
    from orch import health

    health.soon(root)  # ORCH-44: tool logins checked again in the background when the result is stale
    name = agent or adapters.chosen(root)
    adapters.load(name, root)  # refuses a name nobody knows
    notes = [gone] if gone else []  # ORCH-3412: the earlier outside session has ended
    # ORCH-5661: a start that has to wait in line keeps its take-over; a session handing its own ticket on
    # (holder() never counts the caller) is one too, for the process that looks at the line is another
    over = take_over or (holders.working(root, tid) and holders.holder(root, tid) is None)
    model_hint = hint_by = None
    asked_credit = credit  # what the caller named; Usage's own pick is asked for again by a later try
    # only a real new start is asked about: a helper already at work gets the message, nothing is re-routed;
    # an API key start (keystart) or a prepare run is not re-routed either
    asks = not _prepare and not runs._helper_at_work(root, tid, take_over)
    picked: dict = {}

    def held_in_line() -> None:
        how = mode or ("live" if runs_live.available(adapters.load(name, root)) else "oneshot")
        if mode is None and any(i.get("live_retry") for i in runs.undelivered(root, tid)):
            how = "oneshot"  # a live session did not take this input: one step at a time, as below
        runs_live._queue_for_slot(
            root, tid, by, text or f"{by} asked for more work on this ticket.", priority,
            start=runs_live.again(how, agent, fresh, allow, model=model, take_over=over, retry_of=_retry_of),
        )  # fmt: skip

    if credit is None and asks:
        name, model_hint, hint_by = runs._ask_addons(
            root, tid, by, mode, name, agent is not None, notes, over_limit, picked, addons_win, held_in_line
        )
    tells = picked.pop("tells", {})  # ORCH-5433: add-ons that hear when this start has really begun
    from orch import modelpick

    if model in modelpick.MODELS and not modelpick.by_person(tickets.load(root, tid)):
        model_hint, hint_by = model, "this start"
    a = adapters.load(name, root)

    def note_model() -> None:
        """Once the start went (not when it was refused or waits in line): the ticket shows the model it
        runs on, orch's pick and an add-on's narrower one beside it (stage 2 Usage test: no model or a bigger
        one)."""
        if asks and a.get("model_args") and not tickets.is_general(root, tid):
            with contextlib.suppress(Exception):  # a started helper is never undone by its ticket's note
                tickets.start_model(root, tid, model_hint, hint_by, "orch")

    adapters.check_start_folder(name, root)  # live or oneshot, any agent: before anything is claimed
    subscription = None
    other_why = None  # ORCH-5433: why the run is on another account than the answer's first
    if picked.get("subscriptions") and not _prepare:
        from orch import acctrun

        # the ticket's last run on a subscription: tried first, so a resumed conversation stays on its account
        before = startnote.trusted(root, tid, runs.read(root, tid)).get("subscription")
        wanted = picked.pop("subscriptions")
        subscription, said_sub = acctrun.pick(name, wanted, root, previous=before)
        notes += said_sub
        if said_sub:
            other_why = " ".join(said_sub)
        elif subscription and subscription["key"] != wanted[0]["key"]:
            other_why = f"This ticket's last helper ran on {subscription['account']}, so it stays there."
    if picked and not _prepare:
        from orch import keystart

        try:  # the credit Usage picked (ORCH-2795: a model gateway); one it cannot use here starts as usual
            credit = keystart.check(root, name, picked, picked=True)
        except runs.Refused as e:
            asker = picked["by"]
            if startask.must_answer(root, asker, startask.askers(root).get(asker, {})):
                # ORCH-5550: the add-on's switch promises no other account (Only API keys): as its own wait
                w = startask.Wait(asker, f"{picked['account']} cannot be used here: {e}", None)
                _addon_waits(root, tid, by, w, notes, over_limit, addons_win, held_in_line)
            other_why = f"Not started on {picked['account']}: {e} The helper starts as usual."
            notes.append(other_why)
    elif credit is not None:
        from orch import keystart

        credit = keystart.check(root, name, credit)  # plain strings; refused before anything is claimed
        # refusal only (no switch, no hold): asked on every key start, also when a helper looked busy, so a
        # helper that ends between that look and the claim never lets a start through on a spent credit
        if not _prepare:
            _credit_allowed(root, tid, by, name, credit)
    # only a new start on the tool's own login: a key or a stored subscription brings its own
    # (a start no person made is not refused, it waits in line for the sign-in: _wait_for_tool, ORCH-4729)
    if signin_first and brake.is_person(by) and asks and credit is None and not subscription:
        health.refuse_signed_out(root, name, f"orch run start {runs_live.ref(root, tid)}")
    one_step = None  # why this credit cannot open a live session (keystart.live_refusal); None: it can
    if credit is not None:
        from orch import keystart

        one_step = keystart.live_refusal(root, credit)
        if one_step == keystart.KEY_ONE_STEP and mode == "live":
            notes.append(one_step)
    key_live = credit is not None and one_step is None  # ORCH-4376: a model gateway may run live
    said = len(notes)  # what is said from here on is about how the run works (kept on its record, ORCH-2391)
    live_ok = runs_live.available(a)
    asked = mode
    if (
        mode in (None, "live") and (credit is None or key_live) and not _prepare
        and no_live_reason(a, live_ok) == "no-tmux"
    ):  # fmt: skip
        # the live view is on: a start that would open a live terminal is never turned into one step with
        # nothing to open because tmux is missing; it is refused with the line that gets tmux (ORCH-2482)
        why = runs_live.tmux_missing(root)
        if why:
            raise runs.Refused(f"No helper started: {why}")
    if credit is not None and not key_live:
        mode = "oneshot"
        if one_step == keystart.SP_ONE_STEP and asked != "oneshot" and live_ok:
            notes.append(one_step)  # the ticket says why this start has no live session (on its record)
    elif mode is None and any(i.get("live_retry") for i in runs.undelivered(root, tid)):
        mode = "oneshot"  # a live session did not take this input (check_submit): one step at a time now
    elif mode is None:
        mode = "live" if live_ok else "oneshot"
        if not live_ok and a["capabilities"].get("interactive_tmux") and os.name != "nt":
            notes.append(
                "tmux is not installed, so the helper works one step at a time: watch it in Focus. "
                "For a live session you can open, install tmux (on a Mac: brew install tmux)."
            )
    elif mode == "live" and not live_ok:
        notes.append(
            "A live session needs tmux and a helper that can run interactively; working one turn at a time."
        )
        mode = "oneshot"
    if signin_first and (gone_program := adapters.missing_program(a, mode, root)):
        # before anything is claimed: `orch run start` said Started and failed a moment later (ORCH-5111)
        raise runs.Refused(
            f"No helper started: the program of {name} was not found ({gone_program}). "
            "Put it back, or choose another helper: orch config set workspace.agent <name>"
        )
    # why a one-step run has no terminal to watch, on its record for every start (dashboard, CLI, Focus,
    # automation, phone; any computer): Focus says it instead of one line for all (report r-1128-1616-ws)
    no_live = (
        None
        if mode == "live"
        else no_live_reason(
            a, live_ok, credit=credit is not None and not key_live, asked=asked, by=by, prepare=_prepare
        )
    )

    if asks and not brake.is_person(by):
        from orch import limitstop

        # ORCH-179, ORCH-4784: it would only stop again on the used-up limit of what it is about to run on
        why = limitstop.held_words(root, limitstop.source(name, credit, subscription))
        if why:
            runs_live._queue_for_slot(
                root, tid, by, text or f"{by} asked for more work on this ticket.", priority,
                start=runs_live.again(mode, agent, fresh, allow, asked_credit, model, over, _retry_of),
            )  # fmt: skip
            raise runs.Busy(
                f"{runs_live.ref(root, tid)} waits in line: {why}. It starts by itself when that passes.",
                {"pending": True, "held": why},
            )

    def tell_began(run: str) -> None:
        """ORCH-5433: only now, never at the question: a start that waits in line is asked about again."""
        used = credit or subscription or {}
        # it began: its place in line is over; a prepare run leaves a waiting Start there
        startnote.over(root, tid, prepare=_prepare)
        startask.began(
            root, tid, run, name, tells, account=used.get("account"),
            key=subscription["key"] if subscription else None, why=other_why, retry_of=_retry_of,
        )  # fmt: skip

    def start_opts(how: str) -> dict:
        """The start's own choices (runs_live.again plus model and priority), names and words only."""
        o = runs_live.again(how, agent, fresh, allow, credit, take_over=over)
        if model:
            o["model"] = model
        if priority != "normal":
            o["priority"] = priority
        return o

    if asks and credit is None and subscription is None:
        _wait_for_tool(root, tid, by, name, text, priority, mode, agent, fresh, allow, model, over, _retry_of)
    if mode == "live":
        notice = adapters.command_notice(name, mode, root)
        r = runs_live.start_live(
            root,
            tid,
            by,
            name,
            fresh=fresh,
            take_over=take_over,
            busy_text=text,
            priority=priority,
            model_hint=model_hint,
            over_limit=over_limit,
            phone=phone,
            start=runs_live.again("live", agent, fresh, allow, asked_credit, model, over, _retry_of),
            start_opts=start_opts("live"),
            retry_of=_retry_of,
            credit=credit,
            subscription=subscription,
        )
        r["notes"] = notes + r.get("notes", []) + ([notice] if notice else [])
        if gone:
            r["holder_ended"] = gone  # ORCH-3412: the page says it next to "The helper starts"
        if not r.get("pending"):
            r.update(sandbox.say_started(root, tid, r["run"]))
            note_model()
            tell_began(r["run"])
        brake.count_start(root, tid, by)
        return r
    # a one-step helper holds a place too (ORCH-1677): it waits in line like a live start (ORCH-4929: for the
    # same reasons). Prepare was asked already (start_prepare); input for a helper at work and the Chat pass.
    passes = _prepare or runs.snapshot(root, tid).held or tickets.is_general(root, tid)
    free = over_limit or phone or tickets.is_manager(root, tid)
    hold = None if passes else runs_live.may_start(root, tid, by, free=free)

    def in_line(why: str | None = None) -> None:
        runs_live._queue_for_slot(
            root, tid, by, text or f"{by} asked for more work on this ticket.", priority,
            start=runs_live.again("oneshot", agent, fresh, allow, asked_credit, model, over, _retry_of),
        )  # fmt: skip

    if hold:
        in_line()
        raise runs_live.wait_in_line(root, tid, hold)
    notice = adapters.command_notice(name, mode, root)
    if notice:
        notes.append(notice)
    allow = adapters.allow_patterns(allow)
    if allow and not a["capabilities"]["permission_retry"]:
        notes.append(f"{a['label']} cannot be told which tools to allow; --allow was ignored.")
        allow = []
    # ORCH-2502: a start no person made waits in line at orch's own limit, on a busy computer, or right
    # behind another such start (runs_live.auto_hold); looked at and claimed by one process at a time
    with runs_live.auto_place(root, tid, by, in_line, skip=passes or (free and not phone), phone=phone):
        before = tickets.load(root, tid)
        rec, copy_notes = runs.claim_routed(
            root,
            tid,
            by,
            name,
            mode,
            take_over=take_over,
            busy_text=None if _prepare else text,
            prepare=_prepare,
            **({"retry_of": _retry_of} if _retry_of else {}),
            start_opts=start_opts("oneshot"),
            # until the wrapper is spawned this process holds the claim: when it is killed (the dashboard
            # cuts a slow Start off; on Windows that gives no clean-up) the claim reads dead at once and the
            # next Start replaces it, instead of looking alive for the whole lease (ORCH-2362)
            pid=os.getpid(),
        )
    mode_notes = notes[said:]
    notes += copy_notes
    try:
        startnote.began(root, tid, rec, credit, subscription)
        if mode_notes or no_live:
            # why this run has no screen to open, on its record: the ticket page says it and a problem report
            # carries it (ORCH-2391: the words were only printed by the start, lost for a start from a page)
            kept = {"start_note": " ".join(mode_notes)[:400]} if mode_notes else {}
            runs.set_process_fields(
                root, tid, rec["run"], **kept, **({"no_live": no_live} if no_live else {})
            )
        if (
            credit is not None
        ):  # on the run record before the wrapper starts: names and words only, never a value
            runs.set_process_fields(root, tid, rec["run"], credit=credit)
            with contextlib.suppress(Exception):
                tickets.log(root, tid, keystart.start_line(credit), by)
            if one_step == keystart.SP_ONE_STEP:  # ORCH-4376: the ticket says why there is no live session
                with contextlib.suppress(Exception):
                    tickets.log(root, tid, one_step, "orch")
        keep_subscription(root, tid, rec["run"], subscription, by)
        runs.first_brief(root, tid, by, text)
        p = runs.plan(
            root,
            tid,
            fresh=fresh,
            mode=mode,
            allow=allow,
            agent=name,
            prepare=_prepare,
            model_hint=model_hint,
        )
        if p.get("note"):
            notes.append(p["note"])
        if p.get("fresh_why"):
            with contextlib.suppress(Exception):
                tickets.log(root, tid, p["fresh_why"], "orch")
        if p.get("permission_note"):  # the dashboard's Start shows the ticket history, not these notes
            with contextlib.suppress(Exception):
                tickets.log(root, tid, p["permission_note"], "orch")
        log_rel = f".orch/run/logs/{tid}-{rec['run']}.log"
        (root / log_rel).parent.mkdir(parents=True, exist_ok=True)
        cmd = procs.orch_python_argv("run", "_wrap", rec["run"], "--ticket", tid, "--agent", name)
        cmd += ["--fresh"] if fresh else []
        for pat in allow:
            cmd += ["--allow", pat]
        if p["stdin"] is not None:
            sf = runs.run_dir(root) / f"prompt-{rec['run']}.txt"
            runs._atomic(sf, p["stdin"], 0o600)
            cmd += ["--stdin-file", str(sf)]
        if p["session"] and not p["resumed"]:
            cmd += ["--new-session", p["session"]]
        if p["resumed"]:
            cmd += ["--resumed"]
        cmd += ["--items", ",".join(p["item_ids"])] if p["item_ids"] else []
        cmd += ["--"] + p["argv"]
        with open_log(root / log_rel) as errlog:  # a wrapper that dies leaves its traceback in the run log
            proc = subprocess.Popen(
                cmd,
                cwd=root,
                # a start from inside a helper: that helper's key, gateway and MCP door stay with it
                env={
                    **launchenv.without_handed(dict(os.environ)),
                    "ORCH_ROOT": str(root),
                    **diag.trace_env(),
                },
                stdout=subprocess.DEVNULL,
                stderr=errlog,
                **procs.background_popen_kwargs(),
            )
        runs.set_process(root, tid, rec["run"], proc.pid, log=log_rel)
    except BaseException as e:
        runs.drop_refused_start(root, tid, rec["run"], by, name, before, e)
        raise
    note_model()
    brake.count_start(root, tid, by)
    tell_began(rec["run"])
    return {
        **{k: p[k] for k in ("agent", "adapter", "mode", "resumed", "session", "tmux")},
        "run": rec["run"],
        "log": log_rel,
        "notes": notes,
        **sandbox.say_started(root, tid, rec["run"]),
        **({"holder_ended": gone} if gone else {}),
    }


def start_prepare(root: Path, tid: str, by: str, *, agent: str | None = None, answered: bool = False) -> dict:
    """A prepare-only run (Save without starting, ORCH-738): one step at a time (it ends by itself when the
    ticket is filled), in the low-priority line behind work a person started, the ticket stays in Backlog.
    When it cannot run now it waits in line (Busy, pending); when it cannot run at all the ticket stays as
    saved with "Not prepared yet" (Refused), and Start still works.
    answered: the run goes on after the person answered its question (ORCH-4155, prepare.skip_reason)."""
    from orch import prepare, runs_live

    ticket = tickets.load(root, tid)
    if ticket.get("status") != "open" or ticket.get("started") or tickets.hidden_kind(ticket):
        raise runs.Refused("Only a ticket in Backlog that no helper started yet can be prepared.")
    if runs.snapshot(root, tid).held:
        raise runs.Refused("A helper already works on this ticket.")
    why = prepare.skip_reason(root, ticket, answered=answered)  # the guards, no AI call (ORCH-741)
    if why:
        _drop_prepare_slot(root, tid)
        p = ticket.get("prepare") if isinstance(ticket.get("prepare"), dict) else {}
        if p.get("state") == "waiting":  # it waited in line and the guard said no meanwhile: not stuck there
            tickets.set_prepare(root, tid, "not_prepared", "orch", why=why)
        return {"ticket": tid, "prepare": True, "skipped": why}
    out = health_signed_out(root, agent) or _tool_line(root, agent)
    if out:  # ORCH-3774: a prepare run that can only fail never starts; it is prepared after the sign-in
        _drop_prepare_slot(root, tid)
        ok, why = people.start_allowed(root, tid, by)
        if not ok:  # ORCH-4926: orch itself goes on after the sign-in, so it is refused now, as signed in
            tickets.set_prepare(root, tid, "not_prepared", "orch", why=why)
            return {"ticket": tid, "prepare": True, "skipped": why}
        tickets.set_prepare(root, tid, "waiting", "orch", why=out["line"], line=out["line"], signin=True)
        return {"ticket": tid, "prepare": True, "skipped": out["line"], "signin": True}
    if prepare.used(root)["used"] >= prepare.used(root)["limit"]:  # also before it waits in line
        _drop_prepare_slot(root, tid)
        tickets.set_prepare(root, tid, "not_prepared", "orch", why=prepare.LIMIT_WHY)
        return {"ticket": tid, "prepare": True, "skipped": prepare.LIMIT_WHY}
    counted: float | None = None
    from orch import dispatcher, limitstop

    try:
        brake.check_start(root, tid, runs_live.AUTOMATION_BY, count=False)  # like an automatic start (R8.6)
        # paced like a start nobody pressed, and held like one on a busy computer or at orch's own limit
        hold = runs_live.may_start(root, tid, runs_live.AUTOMATION_BY)
        if hold is None:
            # Prepare asks no add-on: it runs on the tool's own login (ORCH-4784)
            limit = limitstop.held_words(
                root, limitstop.source(agent) if agent else limitstop.usual(root)
            ) or dispatcher.budget_hold(root, own_login=True)
            hold = runs_live.Hold(limit) if limit else None
        if hold:
            runs_live._queue_for_slot(
                root, tid, by, f"{by} saved the ticket; it is prepared when a helper is free.", "low",
                prepare=True, start={"answered": True} if answered else None,
            )  # fmt: skip
            tickets.set_prepare(root, tid, "waiting", by)
            why = runs_live.limit_words(hold.limit, runs_live.ref(root, tid)) if hold.limit else hold.why
            raise runs.Busy(
                f"{runs_live.ref(root, tid)} is prepared when a helper is free: {why}", {"pending": True}
            )
        counted = time.time()
        if not prepare.take(root, counted):  # the daily limit per workspace (ORCH-741)
            counted = None
            _drop_prepare_slot(root, tid)
            tickets.set_prepare(root, tid, "not_prepared", "orch", why=prepare.LIMIT_WHY)
            return {"ticket": tid, "prepare": True, "skipped": prepare.LIMIT_WHY}
        r = runs.start(root, tid, by, mode="oneshot", agent=agent, priority="low", _prepare=True)
        if by != runs_live.AUTOMATION_BY:  # start counted it already under that name
            brake.count_start(root, tid, runs_live.AUTOMATION_BY)  # counted once it began, never in line
    except runs.Busy:
        if counted is not None:
            prepare.give_back(root, counted)
        raise
    except Exception as e:
        if counted is not None:
            prepare.give_back(root, counted)
        with contextlib.suppress(Exception):
            tickets.set_prepare(root, tid, "not_prepared", "orch", why=str(e) or e.__class__.__name__)
        raise
    r["prepare"] = True
    return r


def _tool_line(root: Path, agent: str | None) -> dict | None:
    """ORCH-4729: also when the tool is missing, or signed out and never checked here (a new workspace)."""
    from orch import toolhold

    out = toolhold.state(root, agent, ask=True)
    return out if out["line"] else None


def health_signed_out(root: Path, agent: str | None = None) -> dict | None:
    from orch import health

    return health.signed_out(root, agent)


def _drop_prepare_slot(root: Path, tid: str) -> None:
    """A prepare run that will not happen gives up its place in line (a person's queued Start stays)."""
    with contextlib.suppress(Exception), runs.locked(root, tid):
        items = runs._pending_read(root, tid)
        keep = [
            i for i in items
            if i.get("delivered_at") or i.get("via") != "slots" or not i.get("prepare")
        ]  # fmt: skip
        if len(keep) != len(items):
            runs._pending_write(root, tid, keep)
            left = [i for i in keep if i.get("via") == "slots" and not i.get("delivered_at")]
            startnote.queued(root, tid, startnote.line(root, tid, left))


def _start_pressed(root: Path, tid: str, run: str) -> str | None:
    """Who pressed Start while the prepare run worked (claim's Busy path queued that start), or None. A
    helper can write the pending file itself, so with the sandbox on orch's note of this run must say the same
    (startnote)."""
    counts = startnote.counts(root)
    noted = startnote.pressed_by(root, tid, run) if counts else None
    for i in runs.undelivered(root, tid):
        if i.get("kind") == "event" and i.get("via") is None and history.is_person_line(i):
            if not counts or i["by"] == noted:
                return i["by"]
    return None


def _prepared_by(root: Path, tid: str, run: str) -> bool:
    """This run left the ticket Prepared and still in Backlog, not started."""
    t = tickets.load(root, tid)
    p = t.get("prepare") if isinstance(t.get("prepare"), dict) else {}
    return (
        p.get("state") == "prepared"
        and p.get("run") == run
        and t.get("status") == "open"
        and not t.get("started")
    )


def _prepare_spent(root: Path, tid: str) -> float:
    """What the ticket's conversations cost so far (dollars at list price); 0 when unknown. A prepare run
    reads it before its first turn, so its end can tell its own cost from that of earlier runs."""
    with contextlib.suppress(Exception):
        from orch import usage

        return float(usage.spend(root, [tickets.load(root, tid)]).get(tid, {}).get("cost") or 0)
    return 0.0


def _prepare_end(root: Path, tid: str, run: str, rc: int, by: str, spent: float = 0.0) -> None:
    """The prepare run ended: Prepared when the ticket is filled (description, done-when, estimate), else Not
    prepared yet with the reason. Its conversation stays recorded on the ticket for Start (wrap did that).
    `spent`: what the ticket's conversations had cost when this run began (_prepare_spent)."""
    with contextlib.suppress(Exception):
        t = tickets.load(root, tid)
        filled = bool(t.get("description") and t.get("done_when") and t.get("estimate"))
        if rc == 0 and filled:
            tickets.set_prepare(root, tid, "prepared", by, run=run)
            with contextlib.suppress(Exception):  # what it cost, for the line next to the switch (ORCH-3411)
                from orch import prepare

                # this run alone: a ticket is prepared again after a failed run and after an answer to its
                # question, and the earlier runs were counted then (ORCH-5520)
                prepare.record_cost(root, _prepare_spent(root, tid) - spent)
        else:
            why = (
                "the helper stopped with an error"
                if rc != 0
                else "the helper stopped before the ticket was filled"
            )
            tickets.set_prepare(root, tid, "not_prepared", by, why=why, run=run)


# ---------------------------------------------------------------- the wrapper (runs detached)


def workdir_for(root: Path, rec: dict | None, tid: str | None = None) -> Path:
    """The folder this run's agent works in: the record's `folder` when it is a separate copy of this
    workspace
    (worktrees.workdir_for checks that), else the workspace folder."""
    from orch import worktrees

    return worktrees.workdir_for(root, rec, tid)


def _agent_environ(root: Path) -> dict:
    """The agent's environment: ours without ORCH_VIA and ORCH_ADDON. A page or an add-on that started the run
    is not where the agent's own changes come from. ORCH_ROOT (always overwritten) names the workspace, so an
    agent working in a copy of the folder still writes to the real tickets. When a helper starts this run,
    what orch handed to that helper alone (its key, its gateway address and token, the key of its MCP door)
    is left behind (ORCH-5165)."""
    drop = ("ORCH_VIA", "ORCH_ADDON", "ORCH_RUN_TOKEN_FILE")  # the last: runtoken.TOKEN_ENV, its starter's
    env = {k: v for k, v in launchenv.without_handed(dict(os.environ)).items() if k not in drop}
    if os.name != "nt":  # a run started from a terminal app: none of its variables or folders (ORCH-3317)
        env = launchenv.without_terminal(env)
    return {**env, "ORCH_ROOT": str(root)}


def _open_door(root: Path, run: str, tid: str, work: Path, env: dict):
    """ORCH-4618: orch's own MCP door for this run (never blocks a start), and env with what the helper gets
    of it: the door's key, no sign-in."""
    from orch import mcpdoor

    door = mcpdoor.open_for(root, run, tid, work, env)
    return door, {**env, **door.helper_env(env)}


def _close_door() -> None:
    door = sys.modules.get("orch.mcpdoor")  # never opened: nothing to load, nothing to close
    if door is not None:
        door.close_all()


def _boxed(root: Path, run: str, tid: str, name: str, work: Path) -> dict:
    """ORCH-4379: {"box": ...} for _run_turn while the sandbox is not off; {} leaves the turn as it was."""
    try:
        if sandbox.effective(root, tid)["mode"] == "off":
            return {}
    except runs.Refused:
        pass  # a setting nobody can read: box_for refuses this turn and says why
    from orch import sandboxrun

    return {"box": lambda: sandboxrun.box_for(root, run, tid, name, work)}


def _end_boxes() -> None:
    boxes = sys.modules.get("orch.sandboxrun")  # never opened: nothing to load, nothing to end
    if boxes is not None:
        boxes.end_all()


def open_log(path: Path):
    """A run's output file: private (0600) from the first byte, appended to; an old one is made private."""
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    if hasattr(os, "fchmod"):
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o600)
    return os.fdopen(fd, "ab")


def _run_turn(
    argv: list[str],
    root: Path,
    stdin: str | None,
    log: Path,
    env: dict,
    on_started=None,
    on_proc=None,
    watchdog: float | None = None,
    flags: dict | None = None,
    key: dict | None = None,
    box=None,
    on_spoke=None,
):
    """One agent process. Returns (exit code, the output of this turn). watchdog: an agent that wrote no
    output within that many seconds is hung: its process tree is ended (kill_tree: SIGTERM, then SIGKILL)
    and flags["hung"] is set. key: a run on an API key (wrap: root, run, tid, name, credit, turns): the key is
    handed to this process only (keystart.handoff), and the turn's spend is written before and after it.
    box: opens the sandbox of this process (sandboxrun.box_for); None while it is off.
    on_spoke: called at a watched turn's first output, while it still runs."""
    log.parent.mkdir(parents=True, exist_ok=True)
    if box is not None:
        try:
            box = box()
        except (runs.Refused, OSError) as e:
            said = f"{e}\n"
            with open_log(log) as out:
                out.write(said.encode())
            return 1, said
    start = log.stat().st_size if log.exists() else 0
    hand = None
    secret = None
    with open_log(log) as out:
        try:
            pass_fds: tuple = ()
            if key is not None:
                from orch import keystart

                try:
                    hand = keystart.handoff(
                        key["root"],
                        key["run"],
                        key["tid"],
                        key["name"],
                        key["credit"],
                        env,
                        argv[0] if argv else "",
                    )
                except runs.Refused as e:
                    said = f"orch could not hand the API key to the helper: {e}\n"
                    out.write(said.encode())
                    return 1, said
                env, pass_fds, secret = hand.env, hand.pass_fds, hand.secret
                key["n"] = key.get("n", 0) + 1
                key["row"] = f"{key['run']}:{key['n']}"
                try:  # unknown until the turn says otherwise; a paid step that cannot be counted never starts
                    keystart.write_spend(key["root"], key["row"], key["tid"], key["credit"], None)
                except OSError:
                    hand.close()
                    hand.forget()
                    key["row"] = None
                    said = (
                        "orch could not write down the spend of this step, so it did not start the helper.\n"
                    )
                    out.write(said.encode())
                    return 1, said
            env = adapters.with_binary_dir(env, argv)
            if box is not None:
                argv, env = box.wrap(argv, env)
            proc = subprocess.Popen(
                argv,
                cwd=root,
                env=env,
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=os.name != "nt",  # its own group: stop can end it with its helpers
                **({"pass_fds": pass_fds} if pass_fds else {}),
            )
            if hand is not None:
                hand.after_spawn()  # the value into the pipe, both ends closed here
        except OSError as e:
            if hand is not None:
                hand.close()
            said = f"{runs.NOT_STARTED}{e}\n"
            out.write(said.encode())
            return 127, said
        finally:
            if hand is not None:
                hand.close()
                hand.forget()
            env = {}  # nothing below needs it; a key in it does not stay around in this frame
        if box is not None:
            box.started(proc.pid)
        if on_proc:
            on_proc(proc)
        if on_started:
            on_started()  # the input is with the agent now: only then is it delivered
        if stdin is not None:
            with contextlib.suppress(OSError):
                proc.stdin.write(stdin.encode("utf-8"))
                proc.stdin.close()
        if watchdog:
            end = time.monotonic() + watchdog
            while proc.poll() is None:
                if log.stat().st_size > start:
                    if on_spoke:
                        with contextlib.suppress(Exception):  # the end of the turn says it too
                            on_spoke()
                    break  # it is alive: no watch once it said anything
                if time.monotonic() > end:
                    runs.kill_tree(proc.pid)
                    if flags is not None:
                        flags["hung"] = True
                    break
                time.sleep(0.2)
        rc = proc.wait()
        if os.name != "nt":
            # ORCH-2502: the agent leads its own process group; what it left there (its MCP servers and
            # their browsers) ends with it. Nothing left (the usual case): one cheap look, no `ps`.
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, 0)  # raises when the group is empty
                runs.end_leftovers(proc.pid)
        if box is not None:
            box.end()
    if key is not None:
        from orch import keystart

        keystart.scrub_log(log, start, secret)
        secret = None
    with open(log, "rb") as f:
        f.seek(start)
        text = f.read().decode("utf-8", "replace")
    if key is not None and key.get("row"):
        spent = keystart.turn_spend(key["name"], text, key["root"], key["credit"])
        with contextlib.suppress(OSError):
            keystart.write_spend(
                key["root"], key["row"], key["tid"], key["credit"], spent["usd"], spent["tokens"]
            )
        key.setdefault("turns", []).append(spent)
        key["row"] = None
    return rc, text


def _record_turn(
    root: Path, run: str, tid: str, name: str, work: Path, out: str, env: dict | None = None
) -> None:
    """One turn's stdout lines (this turn's only, stderr mixed in: the collector skips what is not its
    format) to the run's record (run_record.collect_turn). Recording never stops a run: a refused record
    (tampered, unavailable) has already left its integrity alert (record._report); anything else (a collector
    that breaks on a new output format, a full disk) leaves one trace under the run, `collector_error` with
    the exception's type (never its message), and the run goes on."""
    try:
        from orch import run_record

        run_record.collect_turn(root, run, tid, name, work, out.splitlines(), env)
    except runs.Refused:
        pass
    except Exception as e:
        with contextlib.suppress(Exception):
            from orch import record

            record.note_lost(root, run, "collector_error", error=type(e).__name__)


def set_process_fields(root: Path, tid: str, run: str, **fields) -> None:
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if rec and rec["run"] == run:
            rec.update(fields)
            runs._write(root, rec)
            startnote.ran(root, tid, run, fields)


def _on_term(root: Path, tid: str, run: str, current: dict) -> None:
    """SIGTERM: end the agent and its helpers too, then leave the claim."""
    if os.name == "nt":
        return
    import signal

    def handler(signum, frame):
        term_release(root, tid, run, current)
        os._exit(143)

    signal.signal(signal.SIGTERM, handler)


def term_release(root: Path, tid: str, run: str, current: dict) -> None:
    """What the SIGTERM handler does before the process ends: stop the agent tree, then leave the claim. The
    tree goes first: waiting out the submit watcher's check (up to 30 s) before it gave a SIGKILL in that
    window an agent left running with its claim (ORCH-3979)."""
    runs._terminating = True
    if current.get("stop") is not None:
        current["stop"].set()  # a live run's submit watcher: it checks and writes nothing more
    proc = current.get("proc")
    if proc is not None and proc.poll() is None:
        runs.kill_tree(proc.pid)
    _close_door()  # its programs lead groups of their own
    _end_boxes()
    if current.get("guard") is not None:  # wait out a check under way before the claim goes
        current["guard"].acquire(timeout=30)  # longer than the worst check: lock wait 10 s + tmux 5 x 3 s
    with contextlib.suppress(Exception):
        runs.release(root, tid, run, signalled=True)


STDIN_NOTICE = "Reading additional input from stdin"  # a tool's notice when stdin is not a terminal


def failure_text(rc: int, out: str) -> str | None:
    """Why a one-step run failed, in the tool's own words (its error result, else its last line); None when it
    did not fail. A stream line with `"is_error": true` (or a `turn.failed`/`error` JSON event) counts even
    with exit code 0. A failed run whose stream ends in error events and has no result line
    (`{"type": "error", "message": ...}`, `{"type": "turn.failed", "error": {"message": ...}}`) is read by
    that event's words, never by a plain line printed before the stream (ORCH-2946: a usage limit was read as
    "Reading additional input from stdin...", so it went unnoticed). A tool's notice that it reads stdin is
    never the reason (ORCH-2950)."""
    if rc != 0:
        event = _stream_error(out)
        if event:
            return event[:200]
    for line in reversed(out.strip().splitlines()):
        line = line.strip()
        if not line or line.startswith(STDIN_NOTICE):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            return line[:200] if rc != 0 else None
        if isinstance(d, dict) and d.get("is_error") is True:
            msg = d.get("result")
            return (msg if isinstance(msg, str) and msg.strip() else "no reason given")[:200]
        if isinstance(d, dict) and d.get("type") in ("turn.failed", "error"):  # a tool's JSON event stream
            err = d.get("error")
            msg = err.get("message") if isinstance(err, dict) else d.get("message")
            return (msg if isinstance(msg, str) and msg.strip() else "no reason given")[:200]
        if rc == 0 or not isinstance(d, dict) or d.get("type") == "result":
            return None if rc == 0 else f"exit code {rc}"
    return f"exit code {rc}" if rc != 0 else None


def _stream_error(out: str) -> str | None:
    """The words of the last error event in a stream that has no result line, else None."""
    found = None
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("type") == "result":
            return None  # the tool's own result line says it (read by failure_text)
        err = d.get("error") if d.get("type") == "turn.failed" else d if d.get("type") == "error" else None
        msg = err.get("message") if isinstance(err, dict) else None
        if isinstance(msg, str) and msg.strip():
            found = " ".join(msg.split())
    return found


def _send_on(root: Path, tid: str) -> bool:
    """ORCH-4721: a one-step run ended its turn with open tasks and nothing asked or waited for: the words
    that send it on wait as input, so the run takes one more turn. True when they were queued."""
    from orch import askcheck

    with contextlib.suppress(Exception):
        text = askcheck.open_tasks_line(root, tid) if brake.paused(root) is None else None
        if text and not runs.undelivered(root, tid):
            runs.pending_add(root, tid, "orch", "event", text)
            return True
    return False


def switch_next_turn(root: Path, tid: str, model: str) -> bool:
    """ORCH-5710: the ticket moved up while a one-step run works on it. Its turn runs to its end on the model
    it started with (a one-step tool cannot change in the middle), so the wrapper takes one more turn, which
    plan() puts on the new model. True when a one-step run will do that; False when none runs, it is a
    session by hand, or a prepare run (the work then starts on the new model)."""
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or (rec.get("mode") or "oneshot") != "oneshot" or not isinstance(rec.get("pid"), int):
            return False
        if rec.get("prepare") or runs.state(rec) != "alive":
            return False
        rec["model_switch"] = {"to": model, "at": tickets.now()}
        runs._write(root, rec)
    return True


def _switch_turn(root: Path, tid: str, run: str) -> bool:
    """ORCH-5710: a one-step turn ended and the ticket moved up during it (switch_next_turn): the fixed words
    that send the helper on wait as input, so the run takes its next turn, on the new model. Not when the
    ticket is not worked on any more, a person stopped the run or automation is paused. True when queued."""
    with contextlib.suppress(Exception):
        from orch import modelpick

        with runs.locked(root, tid):
            rec = runs.read(root, tid)
            to = (rec or {}).get("model_switch", {}).get("to")
            if not rec or rec["run"] != run or not to:
                return False
            del rec["model_switch"]
            runs._write(root, rec)
        if rec.get("stop_requested") or rec.get("prepare") or brake.paused(root) is not None:
            return False
        if tickets.load(root, tid).get("status") != "active":
            return False
        label = modelpick.LABELS.get(to, to)
        runs.pending_add(root, tid, "orch", "event", f"Model moved up to {label}. Go on with the ticket.")
        return True
    return False


def _ask_left_in_reply(root: Path, tid: str, out: str) -> None:
    """A tool that cannot be sent back at the end of its turn (no `stop_hooks`): when its last reply asks the
    person something and the ticket has no open question, one history line says so (ORCH-1760)."""
    with contextlib.suppress(Exception):
        from orch import askcheck

        found = askcheck.nudge(root, tid, askcheck.last_reply_from_stream(out))
        if found:
            tickets.log(root, tid, askcheck.history_text(len(found[1])), "orch")


def _start_hint(root: Path, tid: str) -> str | None:
    """The model this start runs on when it is not the ticket's own (model.start, written by
    tickets.start_model: an add-on's answer, or the start's own choice such as the security review's Opus).
    The wrapper plans every turn after the first itself; without this they ran on the ticket's own model.
    None when the ticket has no such note any more (a person chose a model, or the ticket moved up)."""
    with contextlib.suppress(Exception):
        from orch import modelpick

        ticket = tickets.load(root, tid)
        start = (modelpick.chosen(ticket) or {}).get("start")
        name = start.get("name") if isinstance(start, dict) else None
        if name in modelpick.MODELS and not modelpick.by_person(ticket):
            return name
    return None


def wrap(root: Path, run: str, tid: str, name: str, argv: list[str], **kw) -> int:
    """Run the agent, record its session on the ticket, deliver pending input once, release. A crash inside
    the turn loop (plan, record_session, release raising) still ends the agent, leaves the claim and settles
    the ticket, so it is not left Working until a read path notices (ORCH-3979)."""
    try:
        return _wrap(root, run, tid, name, argv, **kw)
    except Exception:
        with contextlib.suppress(Exception):
            from orch import runtoken

            rec = runs.read(root, tid)
            rec = rec and runtoken.with_processes(root, tid, rec)
            if (
                rec
                and rec["run"] == run
                and runs._running(rec.get("agent_pid"), rec.get("agent_pid_started"))
            ):
                runs.kill_tree(rec["agent_pid"])
        with contextlib.suppress(Exception):
            runs.release(root, tid, run, failed=True)
        with contextlib.suppress(Exception):
            runs.settle(root, tid, f"agent:{name}", ignore_input=True)
        raise
    finally:
        _close_door()
        _end_boxes()


def _wrap(
    root: Path,
    run: str,
    tid: str,
    name: str,
    argv: list[str],
    *,
    fresh: bool = False,
    resumed: bool = False,
    allow: list[str] | None = None,
    stdin: str | None = None,
    new_session: str | None = None,
    item_ids: list[str] | None = None,
) -> int:
    rec = runs.read(root, tid)
    if not rec or rec["run"] != run:
        return 1
    runs.set_process(root, tid, run, os.getpid())
    spent = _prepare_spent(root, tid) if rec.get("prepare") else 0.0  # before its first turn (ORCH-5520)
    os.environ.pop("ORCH_ADDON", None)  # this wrapper's own lines are the run's, not an add-on's
    with contextlib.suppress(Exception):
        tickets.run_started(root, tid, run, name)
    env = {
        **_agent_environ(root),
        **adapters.run_env(name, root),
        "ORCH_RUN": run,
        "ORCH_TICKET": tid,
        "ORCH_AGENT": name,
        **diag.trace_env(),
    }
    work = runs.workdir_for(root, rec, tid)  # a separate copy of the folder, or the workspace itself
    door, env = _open_door(root, run, tid, work, env)
    log = runs.log_file(root, rec) or runs.run_dir(root) / "logs" / f"{tid}-{run}.log"
    mode = rec.get("mode") or "oneshot"
    current: dict = {}
    runs._on_term(root, tid, run, current)

    def on_proc(proc):
        current["proc"] = proc
        runs.set_process_fields(
            root, tid, run, agent_pid=proc.pid, agent_pid_started=runs.pid_started(proc.pid)
        )

    credit = startnote.trusted(root, tid, rec).get("credit")
    credit = credit if isinstance(credit, dict) else None
    key = None
    if credit is not None:  # a run on an API key (keystart.py): the key goes to each turn's process only
        from orch import keystart

        keystart.no_core_dumps()
        key = {"root": root, "run": run, "tid": tid, "name": name, "credit": credit, "turns": []}
    # only an agent that streams its steps is expected to say something at once; others may work quietly
    streams = adapters.caps(name, root).get("stream") and mode == "oneshot"
    watch = runs.start_watchdog_seconds() if streams else None

    def collected(result):  # a streamed turn's stdout lines go to the record (run_record), never stop the run
        if streams:
            _record_turn(root, run, tid, name, work, result[1], env)
        door.turn_over()  # the helper's process is gone: the servers it used end too
        return result

    turns = 0
    sent_on = False
    limit_said = False  # ORCH-5711: the usage limit is said once per run, however many turns stop on it
    base_env = env
    env = _permission_env(root, tid, name, base_env)  # the first turn: planned by the caller just now
    heard: dict = {}
    if watch:  # ORCH-6641: until it shows something this start may still be stopped as hung: not "Working"
        set_process_fields(root, tid, run, unheard=True)

        def spoke():
            set_process_fields(root, tid, run, unheard=False)
            runs.notify_working(root)

        heard["on_spoke"] = spoke
    while True:
        ids = list(item_ids or [])
        turn_items = [i for i in runs._pending_read(root, tid) if i["id"] in ids]
        fresh = startnote.fresh(root, tid, turn_items)
        flags: dict = {}
        rc, out = collected(
            runs._run_turn(
                door.fill(argv),
                work,
                stdin,
                log,
                env,
                (lambda ids=ids: runs.mark_delivered(root, tid, ids)) if ids else None,
                on_proc,
                watch,
                flags,
                key,
                **_boxed(root, run, tid, name, work),
                **heard,
            )
        )
        if flags.get("hung"):  # hung: stop it and start fresh once (its session was never saved)
            with contextlib.suppress(Exception):
                said = f"The helper showed nothing for {round(watch)} seconds. orch stopped it and "
                tickets.log(root, tid, said + "started it again fresh.", "orch")
            p = runs.plan(
                root, tid, fresh=True, mode=mode, allow=allow, agent=name, items=turn_items,
                prepare=bool(rec.get("prepare")), model_hint=_start_hint(root, tid),
            )  # fmt: skip
            argv, stdin, new_session, resumed = p["argv"], p["stdin"], p["session"], False
            env = _permission_env(root, tid, name, base_env, p.get("permissions"))
            flags.clear()
            args = (door.fill(argv), work, stdin, log, env, None, on_proc, watch, flags, key)
            rc, out = collected(runs._run_turn(*args, **_boxed(root, run, tid, name, work), **heard))
        elif resumed and rc != 0 and adapters.session_missing(name, out, root):
            # only "that session does not exist" starts fresh; the input of this turn goes in with it
            p = runs.plan(
                root, tid, fresh=True, mode=mode, allow=allow, agent=name, items=turn_items,
                prepare=bool(rec.get("prepare")), model_hint=_start_hint(root, tid),
            )  # fmt: skip
            # a first start now, as after a hang: failing at once it says why, and the lost id is not kept
            argv, stdin, new_session, resumed = p["argv"], p["stdin"], p["session"], False
            env = _permission_env(root, tid, name, base_env, p.get("permissions"))
            flags.clear()
            args = (door.fill(argv), work, stdin, log, env, None, on_proc, watch, flags, key)
            rc, out = collected(runs._run_turn(*args, **_boxed(root, run, tid, name, work), **heard))
        if flags.get("hung"):  # the last try hung too: no further try; this turn's input waits for the next
            again = [i["id"] for i in turn_items if i.get("via") != "start"]  # a start prompt is made anew
            if runs.undeliver(root, tid, again, fresh):
                with contextlib.suppress(Exception):
                    tickets.log(root, tid, runs.HANG_AGAIN, "orch")
        if watch and rc == 0 and not flags.get("hung"):  # a turn that ended before the watch saw its output
            with contextlib.suppress(Exception):
                heard["on_spoke"]()
        sid = new_session or adapters.parse_session(name, out, root)
        from orch import acctrun

        # saved where this run's account keeps them
        on = startnote.trusted(root, tid, runs.read(root, tid)).get("subscription")
        unsaved = flags.get("hung") or acctrun.transcript_exists(name, on, sid or "", root, work) is False
        if sid and new_session and unsaved:
            sid = None  # orch chose the id, but the tool never saved that conversation: never resume it
        if not sid and resumed and rc == 0:  # a continued conversation: it was used now ("last worked")
            sid = tickets.sessions_for(root, tid, tickets.load(root, tid), name, runs.host())
        if sid:
            if tickets.valid_session_id(sid):
                tickets.record_session(root, tid, name, sid, runs.host())
            else:
                with contextlib.suppress(Exception):
                    tickets.log(root, tid, "Skipped recording an invalid session id.", "orch")
        turns += 1
        if rc == 0 and mode == "oneshot":
            _switch_turn(root, tid, run)  # ORCH-5710: moved up in this turn: the next one, on the new model
        if rc == 0 and mode == "oneshot" and not adapters.load(name, root).get("stop_hooks"):
            _ask_left_in_reply(root, tid, out)  # ORCH-1760: no end-of-turn hook to send it back
            if not sent_on and adapters.load(name, root)["capabilities"]["resume"]:
                sent_on = _send_on(root, tid)  # ORCH-4721: once a run, one more turn for its open tasks
        why = failure_text(rc, out)
        hit = None  # the usage limit it stopped on
        crashed = False  # ORCH-4721: the second crash in a row: no further turn
        now = runs.read(root, tid)
        if why is not None and now and now["run"] == run and now.get("stop_requested"):
            why = None  # we stopped it ourselves (Windows has no SIGTERM handler): a normal end
        if why is not None:  # a person sees why nothing happened (in the ticket's history, Home and Focus)
            from orch import limitstop

            # ORCH-5711: a stop on the usage limit is said once, in orch's own sentence, never also in the
            # tool's raw words
            with contextlib.suppress(Exception):
                hit = limitstop.from_output(out, why)
            limit_line = limitstop.stopped_text(hit) if hit is not None else None
            if turns == 1 and not resumed and not adapters.parse_session(name, out, root):  # never got going
                with contextlib.suppress(Exception):
                    tickets.wait_for_start(
                        root,
                        tid,
                        limit_line or f"The helper stopped before it got going: {why}",
                        f"agent:{name}",
                    )
            with contextlib.suppress(Exception):
                if limit_line is None:
                    tickets.log(root, tid, f"The helper stopped with an error: {why}", f"agent:{name}")
                elif not limit_said:
                    limit_said = True
                    tickets.log(root, tid, limit_line, "agent:helper-watcher")
            with contextlib.suppress(Exception):  # ORCH-179: the watcher starts it again after the reset
                if hit is not None:
                    limitstop.note(root, tid, hit)
                if hit is None and rc not in crashstop.SIGNAL_CODES and rc >= 0:
                    crashed = crashstop.note(root, tid, rec.get("started_at"), f"agent:{name}")
        elif rc == 0:  # a stop is neither a crash nor a good run: the count stays
            with contextlib.suppress(Exception):
                crashstop.clear(root, tid)
        prepared = bool(rec.get("prepare"))  # this turn was Prepare, not work on the ticket
        if prepared:  # marked before the claim goes, so a Start right after sees how it ended
            runs._prepare_end(root, tid, run, rc, f"agent:{name}", spent)
            starter = _start_pressed(root, tid, run) if rc == 0 else None
            # a person pressed Start meanwhile and Prepare ended well: the same conversation goes on into the
            # work. Anything else (an error, not Working) leaves the Start queued for a normal start.
            if starter and _prepared_by(root, tid, run):
                try:
                    tickets.mark_working(root, tid, starter, adapters.load(name, root)["label"])
                    if tickets.load(root, tid).get("status") == "active":
                        rec["prepare"] = False
                        runs.set_process_fields(root, tid, run, prepare=False)
                except Exception:  # noqa: BLE001 - the Start stays queued; this run ends as a prepare run
                    pass
        # a prepare run takes no second turn for anything else (an answer waits for the next run); nor does
        # an agent that could not be started: its input stays unread, so every further turn would only fail
        # the same way (eleven error lines in one run)
        drain = (
            turns <= runs.MAX_DRAIN_TURNS and not flags.get("hung") and brake.paused(root) is None
            and not rec.get("prepare") and not crashed and sandbox.may_go_on(root, tid)
            and not (rc == 127 and out.startswith(runs.NOT_STARTED))
        )  # fmt: skip
        killed = (rc < 0 or rc in crashstop.SIGNAL_CODES) and not flags.get("hung")
        over = runs.release(root, tid, run, keep_if_pending=drain, failed=why is not None, signalled=killed)
        if over["released"]:
            if key is not None and key["turns"]:  # what the run cost on its credit, or that it is unknown
                with contextlib.suppress(Exception):
                    tickets.log(root, tid, keystart.end_line(credit, key["turns"]), f"agent:{name}")
            # ended without finishing or asking: not Working any more (anything still waiting stays queued)
            # ORCH-5711: the usage limit's line already says it stopped. The end of Prepare is no stop: the
            # work has not begun, and a Start pressed meanwhile waits in line and begins by itself
            quiet = hit is not None or (prepared and bool(runs.undelivered(root, tid)))
            text = tickets.NOT_STARTED_TEXT if prepared else None
            runs.settle(root, tid, f"agent:{name}", say=not quiet, ignore_input=True, text=text)
            # ORCH-2541: a place is free (and orch's own pace for the starts no person made has passed):
            # start the line, as a live session's end does. Without it a start held only by that pace (a
            # wake-up due with a repeat) waited for good where no helper watcher runs (Windows VM smoke)
            with contextlib.suppress(Exception):
                from orch import runs_live

                runs_live.start_waiting(root)
            from orch import datalimits

            datalimits.soon(root)  # a workspace nobody looks at is cleaned too (ORCH-5937)
            return 0 if rc == 0 else rc
        with contextlib.suppress(Exception):
            tickets.resume_after_start_wait(root, tid, f"agent:{name}")  # the extra turn is work again
        # input came in meanwhile: one more turn, on the model this start runs on
        p = runs.plan(root, tid, mode=mode, allow=allow, agent=name, model_hint=_start_hint(root, tid))
        argv, stdin, resumed = p["argv"], p["stdin"], p["resumed"]
        env = _permission_env(root, tid, name, base_env, p.get("permissions"))
        new_session = None if p["resumed"] else p["session"]
        item_ids = p["item_ids"]


def _permission_env(root: Path, tid: str, name: str, env: dict, mode: str | None = None) -> dict:
    """env for one turn: none of the adapter's permission settings from orch's own environment, then those of
    the mode the turn was planned in (mode: plan's `permissions`; left out: worked out now as plan does, from
    the ticket's kind, else the workspace). Fails closed: on an error the helper keeps its safety
    questions."""
    try:
        drop = adapters.permission_env_keys(name, root)
    except Exception:  # noqa: BLE001 - cannot tell which: drop every setting that names danger
        drop = {k for k in env if "DANGEROUS" in k}
    out = {k: v for k, v in env.items() if k not in drop}
    try:
        if mode is None:
            perm = sessionmode.for_ticket(root, tickets.load(root, tid))
            mode = sessionmode.tool_mode(name, perm, root) if perm else None
        return {**out, **adapters.permission_env(name, root, mode)}
    except Exception:  # noqa: BLE001
        return out


def _live_key(
    root: Path, run: str, tid: str, name: str, credit: dict, env: dict, argv: list[str], work: Path, sid
):
    """The tool's environment with the gateway's address, token and model names (keystart.handoff, the key
    use recorded first), and the meter that counts the session's spend (its first row written now: a paid
    session that cannot be counted never starts). Refused in plain words, never with the token."""
    from orch import keystart, livespend

    keystart.no_core_dumps()
    hand = keystart.handoff(root, run, tid, name, credit, env, argv[0] if argv else "")
    try:
        out = adapters.with_binary_dir(hand.env, argv)
    finally:
        hand.close()
        hand.forget()
    meter = livespend.Meter(root, tid, run, name, credit, out, work, [sid] if sid else [])
    try:
        meter.start()
    except OSError:
        raise runs.Refused(
            "orch could not write down the spend of this session, so it did not start."
        ) from None
    return out, meter


def _live_sessions(root: Path, tid: str, name: str) -> list[str]:
    """The conversation ids the ticket holds for this tool here (the tool's start hook records a new one)."""
    with contextlib.suppress(Exception):
        sid = tickets.sessions_for(root, tid, tickets.load(root, tid), name, runs.host())
        return [sid] if sid else []
    return []


def _count_live(root: Path, tid: str, run: str, name: str, credit: dict, meter, proc, stop) -> None:
    """Every minute while the session runs: its new spend into the spend log. The account is asked again
    whenever new tokens came in (also of a model with no price: unknown dollars are not free) and at least
    every livespend.CHECK_EVERY looks; when it has nothing left (the add-ons with before_start refuse the
    credit, as at a start) the session is stopped with plain words. Never raises: counting must not end
    the session."""
    from orch import livespend, startask

    quiet = 0
    while not stop.wait(livespend.interval()):
        before = sum(meter.totals()[1:])
        with contextlib.suppress(Exception):  # a look that failed is tried again next minute
            meter.look(_live_sessions(root, tid, name))
        quiet += 1
        if stop.is_set() or (sum(meter.totals()[1:]) == before and quiet < livespend.CHECK_EVERY):
            continue
        quiet = 0
        try:
            startask.ask(root, tid, f"agent:{name}", "oneshot", name, True, credit=credit)
        except startask.Wait as w:
            with contextlib.suppress(Exception):
                said = f"orch stopped the live session on {credit['account']}: {w.why}"
                tickets.log(root, tid, said, "orch")
            with contextlib.suppress(Exception):
                proc.terminate()
            return
        except Exception:  # noqa: BLE001 - an add-on that cannot answer stops nothing
            continue


def _live_spend_end(root: Path, tid: str, name: str, credit: dict, meter) -> None:
    """The last look once the tool ended, then the ticket's line of what the session cost on its account."""
    from orch import keystart, livespend

    with contextlib.suppress(Exception):
        meter.look(_live_sessions(root, tid, name))
    with contextlib.suppress(Exception):
        line = keystart.end_line(credit, meter.turns())
        try:
            tickets.log(root, tid, line, f"agent:{name}")
        except tickets.ClosedRefused:  # Done or Dropped ended the session: orch's own line, not the helper's
            tickets.log(root, tid, line, "orch")
        livespend.forget(root, meter.run)


def wrap_live(root: Path, run: str, tid: str, name: str, argv: list[str], new_session: str | None) -> int:
    """The pane process of a live run: the agent runs on the pane's terminal; this waits for it to end."""
    rec = runs.read(root, tid)
    if not rec or rec["run"] != run:
        return 1
    runs.set_process(root, tid, run, os.getpid())
    from orch import runs_live

    if runs_live.tmux_bin() not in (None, runs_live.BUILTIN):  # it runs: the terminal closes with it again
        with contextlib.suppress(Exception):
            runs_live.tmux(
                root, "set-option", "-w", "-u", "-t", runs_live.target(tid), "remain-on-exit", timeout=5
            )
    os.environ.pop("ORCH_ADDON", None)  # this wrapper's own lines are the run's, not an add-on's
    with contextlib.suppress(Exception):
        tickets.run_started(root, tid, run, name)
    env = {
        **_agent_environ(root),
        **adapters.run_env(name, root),
        "ORCH_RUN": run,
        "ORCH_TICKET": tid,
        "ORCH_AGENT": name,
        **diag.trace_env(),
    }
    # guard: in-process lock between the submit watcher thread and the SIGTERM handler (the run lock is per
    # process, so it does not keep them apart); stop: set by either, the watcher writes nothing after it
    current: dict = {"guard": threading.Lock(), "stop": threading.Event()}
    runs._on_term(root, tid, run, current)
    if os.name != "nt":
        import signal

        signal.signal(signal.SIGINT, signal.SIG_IGN)  # Escape/^C belong to the agent, not to this wrapper
    credit = startnote.trusted(root, tid, rec).get("credit")
    credit = credit if isinstance(credit, dict) else None
    meter = box = None
    try:
        work = runs.workdir_for(root, rec, tid)
        door, env = _open_door(root, run, tid, work, env)
        argv = door.fill(argv)
        env = _permission_env(root, tid, name, env)  # the mode the caller planned this start in, just now
        if credit is not None:  # ORCH-4376: a model gateway; the key goes to the tool's process alone
            env, meter = _live_key(root, run, tid, name, credit, env, argv, work, rec.get("spend_session"))
        if open_box := _boxed(root, run, tid, name, work).get("box"):
            box = open_box()
            argv, env = box.wrap(argv, env)
        proc = subprocess.Popen(argv, cwd=work, env=env)
    except (OSError, runs.Refused) as e:
        said = (
            f"orch could not hand the API key to the helper: {e}"
            if isinstance(e, runs.Refused)
            else f"The helper could not be started: {e}"
        )
        print(
            said if isinstance(e, runs.Refused) else f"orch could not start the agent: {e}", file=sys.stderr
        )
        if meter is not None:  # the session never ran: it cost nothing (not unknown)
            from orch import keystart, livespend

            with contextlib.suppress(Exception):
                keystart.write_spend(root, f"{run}:live", tid, credit, 0.0)
                livespend.forget(root, run)
        with contextlib.suppress(Exception):
            tickets.wait_for_start(root, tid, said, f"agent:{name}")
        _close_door()
        _end_boxes()
        runs.release(root, tid, run, failed=True)
        return 127 if isinstance(e, OSError) else 1
    finally:
        env = {}  # nothing below needs it; a key in it does not stay around in this frame
    if box is not None:
        box.started(proc.pid)
    current["proc"] = proc
    runs.set_process_fields(root, tid, run, agent_pid=proc.pid, agent_pid_started=runs.pid_started(proc.pid))
    counter = None
    if meter is not None:
        counter = threading.Thread(
            target=_count_live, args=(root, tid, run, name, credit, meter, proc, current["stop"]), daemon=True
        )
        counter.start()
    with contextlib.suppress(Exception):  # the tool's first-run screens: passed here, never blocks the run
        from orch import runs_live

        runs_live.watch_start(root, tid, run, name, proc)
    # pasted input really goes in (Enter again, else a one-step run). Started only after watch_start and
    # joined before anything else here: the run lock is per process, so this thread must never overlap
    # another user of it in this wrapper.
    watcher = None
    with contextlib.suppress(Exception):
        from orch import runs_live

        args = (root, tid, run, proc, current["guard"], current["stop"])
        watcher = threading.Thread(target=runs_live.watch_submit, args=args, daemon=True)
        watcher.start()
    rc = proc.wait()
    _close_door()
    _end_boxes()
    current["stop"].set()  # nothing more is checked or written by the watcher from here on
    if watcher is not None:
        watcher.join(30)  # one check at most: run lock wait 10 s + its tmux calls (3 s each)
    if counter is not None:
        counter.join(30)
        _live_spend_end(root, tid, name, credit, meter)
    if os.name != "nt" and os.getpgrp() == os.getpid():
        # ORCH-2502: the MCP servers the tool left in this pane end with it. Only as the pane's own process
        # (it leads the group): never in a group this process merely shares with whoever started it
        runs.end_leftovers(os.getpgrp())
    if new_session and rc == 0:
        tickets.record_session(root, tid, name, new_session, runs.host())
    now = runs.read(root, tid)
    said, failed = None, False
    if now and now["run"] == run and not now.get("stop_requested"):  # a person sees it ended (not our Stop)
        said = "The live session ended."
        failed = rc > 0  # a signal (negative rc) is a plain end, not an error
        if failed:
            said = f"The live session ended with an error (exit code {rc})."
        with contextlib.suppress(Exception):
            tickets.log(root, tid, said, f"agent:{name}")
        if failed:
            runs.say_chat_start_died(root, tid, now)
        with contextlib.suppress(Exception):  # ORCH-4721: two crashes in a row stop the automatic starts
            from orch import tend

            if rc == 0:
                crashstop.clear(root, tid)
            elif rc > 0 and rc not in crashstop.SIGNAL_CODES and tend.limit_of(root, now) is None:
                crashstop.note(root, tid, now.get("started_at"), f"agent:{name}")
    again = bool(now and now["run"] == run and now.get("restart") and now.get("live_retry"))
    killed = rc < 0 or rc in crashstop.SIGNAL_CODES
    runs.release(
        root, tid, run, failed=failed, signalled=killed
    )  # input still waiting stays in the pending file for the next start
    # no agent reads what waits now: Ready, the input stays queued (the automation host may start the next)
    runs.settle(root, tid, f"agent:{name}", say=said is None, ignore_input=True)
    if again:  # orch ended the session itself (input not taken): start once more, one step at a time
        with contextlib.suppress(Exception):
            from orch import runs_live as _rl

            _rl.restart_after_give_up(root, tid, name)
    (runs.run_dir(root) / f"hooks-{run}.json").unlink(missing_ok=True)
    with contextlib.suppress(Exception):
        from orch import runs_live

        runs_live.start_waiting(root)
    return rc


from orch import runs  # noqa: E402  (see the module text above)
