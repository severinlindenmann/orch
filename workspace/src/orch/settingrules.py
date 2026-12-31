"""Who may change a workspace setting (ORCH-4150): one table for `orch config set` and the Settings page.

Each setting has one rule, the words on the page in brackets:
- `person`   (Only you): only a person changes it; a helper is refused whatever the value.
- `stricter` (Helpers may only make it stricter): a helper may turn it off or lower it; turning it on or
  raising it is a person's choice. A refused helper is told to ask with a run card the person applies in one
  click (the dispatcher's way, ORCH-2964).
- `helper`   (Helpers may change it): anyone.

`guard` is called by `orch config set` before any per-key code, so the page (which runs the same command with
`--by human:...`) and the terminal cannot drift apart. `table` gives the page each setting's rule and value.
"""

from __future__ import annotations

import math
import shlex
from collections.abc import Callable
from pathlib import Path

from orch import config
from orch.errors import Refused

PERSON, STRICTER, HELPER = "person", "stricter", "helper"
WORDS = {
    PERSON: "Only you",
    STRICTER: "Helpers may only make it stricter",
    HELPER: "Helpers may change it",
}

# key: (rule, plain name used in a refusal, kind) where kind says what "wider" means for a stricter rule:
# "on" = turning it on, "more" = a larger number, "none-more" = a larger number or no limit at all,
# "copies" = copies made more often, "named" = naming a ticket or repository (off is the only narrower value),
# "subset" = adding an entry to a comma-separated list, "sandbox" = what sandbox.wider says.
RULES: dict[str, tuple[str, str, str]] = {
    # Safety rules
    "workspace.protected_machines": (PERSON, "the protected machines", ""),
    "workspace.ios_builds": (PERSON, "where iPhone apps are built", ""),
    "workspace.helpers_priority": (PERSON, "whether helpers give way to other programs", ""),
    "github.accounts": (PERSON, "which GitHub login merges for you", ""),
    "sandbox.mode": (STRICTER, "the helper sandbox", "sandbox"),
    "sandbox.network": (STRICTER, "the network of helpers", "sandbox"),
    "sandbox.hosts": (STRICTER, "the addresses helpers may reach", "sandbox"),
    "sandbox.engine": (STRICTER, "what runs helpers inside their limits", "sandbox"),
    # What orch runs or does with your own rights, also after the helper that set it is gone (ORCH-5172)
    "workflow.copy_setup": (PERSON, "the command that prepares a new copy", ""),
    "workflow.copies": (STRICTER, "how often tickets get their own copy", "copies"),
    "workflow.copies_max": (STRICTER, "the most separate copies at once", "more"),
    "github.unblock": (STRICTER, "the Merge unblocker", "named"),
    "github.unblock_merge": (STRICTER, "merging blocked pull requests with your GitHub login", "on"),
    "github.unblock_bases": (STRICTER, "the branches merged into with your GitHub login", "subset"),
    "github.dev_expert": (STRICTER, "the Development expert", "named"),
    "github.dev_expert_repo": (STRICTER, "the Development expert's repository", "named"),
    "workflow.agents_may_finish": (STRICTER, "helpers marking tickets Done", "on"),
    "workflow.reviewer": (STRICTER, "the Reviewer accepting finished work", "on"),
    # Limits
    "workspace.live_max": (STRICTER, "the helper limit (Never more than)", "none-more"),
    "workspace.auto_max": (STRICTER, "helpers working at once", "more"),
    "workspace.background_max": (STRICTER, "background tasks", "more"),
    "workspace.background_load": (STRICTER, "the load background tasks wait for", "more"),
    "workspace.live_idle_minutes": (STRICTER, "how long a quiet live session stays open", "more"),
    "workflow.prepare_daily_limit": (STRICTER, "tickets prepared per day", "more"),
    "workflow.prepare_on_save": (STRICTER, "preparing new tickets when you save", "on"),
    "workflow.dispatcher": (STRICTER, "starting tickets by themselves", "on"),
    "workflow.budget_cap_percent": (STRICTER, "use of the weekly budget", "more"),
    "workflow.dispatcher_helpers": (STRICTER, "helpers working at once", "more"),
    "workflow.watchdog": (STRICTER, "the watchdog starting a helper when something fails", "on"),
    "workflow.ready_low": (STRICTER, "when To do is filled from Backlog", "more"),
    "workflow.ready_fill": (STRICTER, "tickets moved to To do at once", "more"),
    "workflow.findings_per_job": (STRICTER, "findings one job makes in a day", "none-more"),
    "workflow.findings_unstarted": (STRICTER, "findings waiting that nobody started", "none-more"),
    "workflow.review_cards": (STRICTER, "cards waiting on Review", "none-more"),
    "workflow.queue_builds": (STRICTER, "the merge queue length up to which builds start", "none-more"),
    "github.comment_per_hour": (STRICTER, "GitHub comments per hour", "more"),
    "github.pr_per_hour": (STRICTER, "GitHub pull requests per hour", "more"),
    "github.merge_per_hour": (STRICTER, "GitHub merges per hour", "more"),
    "github.other_per_hour": (STRICTER, "other GitHub writes per hour", "more"),
    # Finishing and review
    "workflow.reviewer_answers": (STRICTER, "the Reviewer answering routine questions", "on"),
    "workflow.reviewer_look": (STRICTER, "the second look on bigger work", "on"),
    "workflow.sort": (STRICTER, "sorting incoming items to a ticket", "on"),
    "workflow.decision_first": (HELPER, "review cards starting with the decision", ""),
    # Report a problem
    "diag.report_tickets": (STRICTER, "problem reports becoming tickets", "on"),
    # Your helper: Model for each kind of work (the model of one ticket stays `orch ticket model`)
    **{f"models.{k}": (PERSON, "the model for each kind of work", "") for k in config.MODEL_KINDS},
    **{k: (PERSON, "what your phone is told about", "") for k in config.NOTIFY_KEYS},
}


# Settings whose `orch config set` branch already refused a helper before ORCH-4150, with its own words
# (tests and docs quote them): guard leaves them to that branch. test_settingrules checks every rule holds.
CHECKED_BEFORE = frozenset(
    {
        "workspace.protected_machines",
        "workspace.ios_builds",
        "github.accounts",
        "workflow.prepare_daily_limit",
        "workflow.prepare_on_save",
        "workflow.dispatcher",
        "workflow.dispatcher_helpers",
        "workflow.watchdog",
        "workflow.budget_cap_percent",
        "workflow.reviewer_answers",
        "workflow.reviewer_look",
        "workflow.sort",
        "sandbox.mode",  # sandbox.set_value: also for one ticket (--ticket)
        "sandbox.network",
        "sandbox.hosts",
        "sandbox.engine",
    }
)


def _current(root: Path, key: str):
    """The value in force now (defaults included), as the reader of that setting sees it."""
    from orch import devexpert, ghlimit, procs, report_tickets, unblock

    readers: dict[str, Callable[[], object]] = {
        "workspace.live_max": lambda: config.live_max(root),
        "workspace.auto_max": lambda: config.auto_max(root),
        "workspace.background_max": lambda: procs.bg_limits(root)[0],
        "workspace.background_load": lambda: procs.bg_limits(root)[1],
        "workspace.live_idle_minutes": lambda: config.live_idle_minutes(root),
        "workflow.prepare_daily_limit": lambda: config.prepare_daily_limit(root),
        "workflow.prepare_on_save": lambda: config.prepare_on_save_on(root),
        "workflow.dispatcher": lambda: config.dispatcher_on(root),
        "workflow.watchdog": lambda: config.watchdog_on(root),
        "workflow.dispatcher_helpers": lambda: config.dispatcher_helpers(root),
        "workflow.budget_cap_percent": lambda: config.budget_cap_percent(root),
        "workflow.ready_low": lambda: config.ready_low(root),
        "workflow.ready_fill": lambda: config.ready_fill(root),
        **{f"workflow.{k}": lambda k=k: config.work_limit(root, k) for k in config.WORK_LIMITS},
        "workflow.reviewer_answers": lambda: config.reviewer_answers_on(root),
        "workflow.reviewer_look": lambda: config.reviewer_look_on(root),
        "workflow.sort": lambda: config.sort_mode(root) != "off",
        "workflow.decision_first": lambda: config.decision_first_on(root),
        "diag.report_tickets": lambda: report_tickets.enabled(root),
        "workspace.protected_machines": lambda: config.protected_machines(root),
        "workspace.ios_builds": lambda: config.ios_builds(root),
        "workspace.helpers_priority": lambda: config.helpers_priority(root),
        "workflow.copy_setup": lambda: config.copy_setup(root),
        "workflow.copies": lambda: config.copies_mode(root),
        "workflow.copies_max": lambda: config.copies_max(root),
        "github.unblock": lambda: unblock.role(root),
        "github.unblock_merge": lambda: unblock.merge_on(root),
        "github.unblock_bases": lambda: ",".join(unblock.bases(root)),
        "github.dev_expert": lambda: devexpert.role(root),
        "github.dev_expert_repo": lambda: devexpert.repo(root),
        "workflow.agents_may_finish": lambda: config.agents_may_finish(root),
        "workflow.reviewer": lambda: config.reviewer_on(root),
    }
    if key.startswith("sandbox."):
        from orch import sandbox

        if key == "sandbox.engine":
            return sandbox.chosen(root)
        v = sandbox.workspace(root)[key.split(".", 1)[1]]
        return ",".join(v) if isinstance(v, list) else v
    if key.startswith("models."):
        return config.model_rule(root, key.split(".", 1)[1])
    if key == "notify.quiet":
        q = config.quiet_hours(root)
        return f"{q[0] // 60:02d}:{q[0] % 60:02d}-{q[1] // 60:02d}:{q[1] % 60:02d}" if q else "off"
    if key.startswith("notify."):
        return config.notify_on(root, key.split(".", 1)[1])
    if key in ghlimit.SETTING_KEYS:
        return ghlimit.limits()[ghlimit.SETTING_KEYS[key]]
    return readers[key]() if key in readers else None


def _number(text: str) -> float | None:
    """A number the person or helper typed; None for 'none', 'off', '0' (no limit) or anything else."""
    t = str(text).strip().lower()
    if not t.isascii():
        return None
    try:
        n = float(t)
    except ValueError:
        return None
    return n if math.isfinite(n) else None  # nan compares False with everything: never "not wider"


def wider(root: Path, key: str, value: str) -> bool:
    """Would this value let helpers do more than the value in force now? Only for `stricter` settings.
    Fails closed: only an explicit off word, or a plain number at most the value now, counts as not wider."""
    rule, _name, kind = RULES[key]
    if rule != STRICTER:
        return False
    if kind == "sandbox":
        from orch import sandbox

        return sandbox.wider(root, key, value)
    v = str(value).strip().lower()
    if kind == "on":
        return v != "off" and not _current(root, key)
    if kind == "copies":
        order = config.COPIES_MODES  # off < together < always
        return v not in order or order.index(v) > order.index(_current(root, key))
    if kind == "subset":  # fewer or the same entries as now
        items = {b.strip() for b in str(value).split(",") if b.strip()}
        return not items <= set(str(_current(root, key)).split(","))
    if kind == "named":  # the value in force is kept as it is, or switched off
        return v not in ("off", "none", "") and v != str(_current(root, key) or "").lower()
    old = _current(root, key)
    new = _number(v)
    if kind == "none-more" and old is None:  # no limit now: any number is stricter
        return new is None or new <= 0
    if new is None or new < 0 or old is None or (kind == "none-more" and new == 0):
        return True  # 0 is "no limit" for helpers at once, but "none at all" for a daily limit
    return new > float(old)


def is_person(who: str) -> bool:
    return str(who).startswith("human:")


def guard(root: Path, key: str, value: str, who: str) -> None:
    """Refuse a helper's change that its rule does not allow. A person is never refused here."""
    if key not in RULES or key in CHECKED_BEFORE or is_person(who):
        return
    rule, name, kind = RULES[key]
    if rule == PERSON:
        raise Refused(f"Only a person changes {name}. Ask the owner on your ticket with orch ask.")
    if rule == STRICTER and wider(root, key, value):
        verb = {"on": "turns on", "named": "sets", "subset": "adds to"}.get(kind, "raises")
        raise Refused(
            f"Only a person {verb} {name}; making it stricter is fine. Ask with a card they apply in one "
            f'click: orch ask <ticket> "Change {name}?" --run '
            + shlex.quote(f"orch config set {key} -- {shlex.quote(str(value))}")
        )


def table(root: Path) -> list[dict]:
    """Every setting with its rule, the words for the page and the value in force now."""
    out = []
    for key, (rule, name, _kind) in RULES.items():
        try:
            value = _current(root, key)
        except Exception:  # noqa: BLE001  a setting that cannot be read shows as unknown, never breaks the page
            value = None
        out.append({"key": key, "rule": rule, "who": WORDS[rule], "name": name, "value": value})
    return out
