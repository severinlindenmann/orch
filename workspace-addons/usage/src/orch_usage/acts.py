"""`orch usage act <verb> --by <actor> --json -- <target>`: the page's clicks (sent by the dashboard as the person).

Each verb's target is one plain line the add-on checks itself; it becomes the same command a person would type, so
the rules, refusals and history lines are the CLI's own:

    limit      <account>:<period>:<value>[:<YYYY-MM-DD>]   value: 90, 90%, $100 or none (remove that limit)
    period     <account>:<old period>:<new period>[:<YYYY-MM-DD>]
    stop       <account>:<model>:<percent|none>   a subscription's stop for one model (haiku sonnet opus fable),
               a percent of that model's week (ORCH-4397)
    order      <account>:up | <account>:down | <account>:<place>   (place: 1 is used first)
    on, off    <account>
    end        <account>:<YYYY-MM-DD>[T<HH:MM>] | <account>:reset | <account>:none   (the workspace's time zone)
    for        <account>:<kind>[,<kind>...] | <account>:any      kinds: lead code reviews builds scripts helpers
    model      <account>:small | <account>:first | <account>:any
    together   <provider>:<value>                                   value: $100 or none (all its accounts together)
    add        <provider>:<api-key|helper-tool>:<name>:<kinds|any>:<value|none>:<YYYY-MM-DD|->:<label>
               name: what the credit skill calls it (never the key); the day: when its month starts again
    remove     <account>
    restore    <account>                                            a removed API credit or helper tool comes back
    check      <account>                                            a model gateway: one tiny message through it
    save       <e_ item> with --value=<revision>, the form on stdin  a model gateway's setup (gateway.save): the
               dashboard's Save sends the token on stdin only, never in the argv, a log or an answer
    left       <account>:<value>                                   value: $74, 0 or none (what is left now)
    switching  on | off
    pace       on | off   (order by pace; off = the order stays as the person set it, Keep my order; ORCH-6599)
    route      start | switch   (how helpers get an account: one account per helper, or the login is switched)
    show       <tool>:on | <tool>:off | copilot:on | copilot:off   (a subscription shown only, ORCH-4398)
    switcher   follow | take-over   (another workspace switches the accounts: follow it, or switch from here)
    seen       all-at-limit|switch-failed|runs-out|lapses:<since>   (Got it on a warning card; since = its start time)
    share      preset:<save|even|sub> | week:<10-100>:<weekday> | api:<none|kind,kind> | tool:<0-20>
               | ahead:<api|tool|both|none>:<dollars> | clear      (how helper work is spread, ORCH-657)
"""

from __future__ import annotations

import re
from pathlib import Path

from . import store
from .store import Refused

VERBS = (
    "limit",
    "period",
    "order",
    "stop",
    "on",
    "off",
    "end",
    "switching",
    "pace",
    "route",
    "switcher",
    "share",
    "seen",
    "for",
    "model",
    "together",
    "add",
    "remove",
    "left",
    "restore",
    "check",
    "show",
)
_ACC = r"a_[a-z0-9]{6}"
_PERIOD = r"5h|week|month|until"
_DAY = r"\d{4}-\d\d-\d\d"
_DAY_TIME = r"\d{4}-\d\d-\d\d(?:T\d\d:\d\d)?"
_KIND = "|".join(store.KINDS)
_VALUE = r"none|\$?\d{1,7}(?:\.\d{1,4})?[%$]?"
_MONEY = r"none|\$?\d{1,7}(?:\.\d{1,4})?\$?"
_PROVIDER = r"[a-z][a-z0-9-]{0,31}"
_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}"
_LABEL = r"[^\W_][\w /._()&+-]{0,63}"  # letters of every language (ORCH-6729); usage.js LABEL is the same
_KINDS = rf"any|(?:{_KIND})(?:,(?:{_KIND})){{0,5}}"
PATTERNS = {
    "limit": re.compile(rf"({_ACC}):({_PERIOD}):({_VALUE})(?::({_DAY}))?"),
    "period": re.compile(rf"({_ACC}):({_PERIOD}):({_PERIOD})(?::({_DAY}))?"),
    "order": re.compile(rf"({_ACC}):(up|down|[1-9]\d{{0,2}})"),
    "stop": re.compile(rf"({_ACC}):({'|'.join(store.MODEL_FAMILIES)}):(none|\d{{1,3}}(?:\.\d{{1,2}})?%?)"),
    "on": re.compile(rf"({_ACC})"),
    "off": re.compile(rf"({_ACC})"),
    "end": re.compile(rf"({_ACC}):({_DAY_TIME}|reset|none)"),
    "switching": re.compile(r"(on|off)"),
    "pace": re.compile(r"(on|off)"),
    "route": re.compile(r"(start|switch)"),
    "for": re.compile(rf"({_ACC}):({_KINDS})"),
    "model": re.compile(rf"({_ACC}):(small|first|any)"),
    "together": re.compile(rf"({_PROVIDER}):({_MONEY})"),
    "add": re.compile(
        rf"({_PROVIDER}):(api-key|helper-tool):({_NAME}):({_KINDS}):({_MONEY}):({_DAY}|-):({_LABEL})"
    ),
    "remove": re.compile(rf"({_ACC})"),
    "left": re.compile(rf"({_ACC}):({_MONEY})"),
    "restore": re.compile(rf"({_ACC})"),
    "check": re.compile(rf"({_ACC})"),
    "switcher": re.compile(r"(follow|take-over)"),
    "show": re.compile(r"([a-z][a-z0-9-]{0,31}):(on|off)"),  # a name of others.readers()
    "seen": re.compile(r"(all-at-limit|switch-failed|runs-out|lapses):(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)"),
    "share": re.compile(
        r"(preset):(save|even|sub)|(week):(\d{2,3}):(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
        rf"|(api):(none|(?:{_KIND})(?:,(?:{_KIND})){{0,5}})|(tool):(\d{{1,2}})"
        r"|(ahead):(api|tool|both|none):(\d{1,4}(?:\.\d{1,2})?)|(clear)"
    ),
}
NOT_THIS = "That is not something Usage can change. Reload the page and try again."


def argv_for(root: Path, verb: str, target: str, by: str | None) -> list[str]:
    """The CLI words for one click (no `--dir`, no `--json`). Refused when the verb or target is not one of the
    fixed shapes above: nothing of the target reaches the command line unchecked."""
    if verb not in VERBS:
        raise Refused(f"Usage has no '{verb}' action.")
    m = PATTERNS[verb].fullmatch(target or "")
    if not m:
        raise Refused(NOT_THIS)
    g = m.groups()
    # the dashboard names the person as human:<name>; a name with spaces becomes one word for the history
    who = ["--by", re.sub(r"\s+", "_", by.strip())[:70]] if by and by.strip() else []
    if verb == "limit":
        acc, period, value, until = g
        return ["limit", acc, value, "--period", period, *(["--until", until] if until else []), *who]
    if verb == "stop":
        acc, model, value = g
        value = value if value == "none" or value.endswith("%") else value + "%"
        return ["limit", acc, value, "--model", model, *who]
    if verb == "period":
        acc, old, new, until = g
        return ["period", acc, new, "--of", old, *(["--until", until] if until else []), *who]
    if verb == "order":
        acc, way = g
        accounts = store.load(root)["accounts"]
        a = store.find(accounts, acc)
        place = a["order"] - 1 if way == "up" else a["order"] + 1 if way == "down" else int(way)
        shown = sum(1 for x in accounts if not x.get("removed")) or len(accounts)
        return ["order", acc, str(max(1, min(place, shown))), *who]
    if verb in ("on", "off"):
        return [verb, g[0], *who]
    if verb == "end":
        return ["end", g[0], g[1], *who]
    if verb == "for":
        return ["for", g[0], *g[1].split(","), *who]
    if verb == "model":
        return ["model", g[0], g[1], *who]
    if verb == "together":
        return ["together", g[0], g[1], *who]
    if verb == "add":
        provider, type_, name, kinds, value, resets, label = g
        out = ["add", label.strip(), "--provider", provider, "--type", type_, "--name", name]
        out += ["--for", *kinds.split(",")] if kinds != "any" else []
        out += ["--limit", value] if value != "none" else []
        out += ["--resets", resets] if resets != "-" else []
        return [*out, *who]
    if verb in ("remove", "restore", "check"):
        return [verb, g[0], *who] if verb != "check" else ["check", g[0]]
    if verb == "left":
        return ["left", g[0], g[1], *who]
    if verb == "seen":
        return ["seen", g[0], "--since", g[1], *who]
    if verb == "share":
        return ["share", *_share_words([x for x in g if x is not None]), *who]
    if verb == "switcher":
        return [g[0], *who]
    if verb == "pace":
        return ["pace", g[0], *who]
    if verb == "route":
        return ["route", g[0], *who]
    if verb == "show":
        from . import others

        if g[0] not in others.readers():  # the names come from the adapters, not from a fixed pattern
            raise Refused(NOT_THIS)
        return ["show", g[0], g[1], *who]
    return ["switching", g[0], *who]


def _share_words(parts: list[str]) -> list[str]:
    head, rest = parts[0], parts[1:]
    if head == "preset":
        return ["--preset", rest[0]]
    if head == "week":
        return ["--week", rest[0], "--day", rest[1]]
    if head == "api":
        return ["--api", rest[0]]
    if head == "tool":
        return ["--tool", rest[0]]
    if head == "ahead":
        return ["--ahead", rest[0], "--dollars", rest[1]]
    return ["--clear"]
