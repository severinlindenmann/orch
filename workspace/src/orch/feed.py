"""The workspace's activity as one stream (orch.feed/1, contracts/feed.md): what helpers, people and orch did,
in plain words, since a time. Read by `orch activity` and the dashboard's /api/activity (ORCH-4231).

Nothing new is recorded here. Every event comes from what orch already keeps:
  - the activity record (.orch/record, orch.activity/1): helper steps, files a step wrote, helpers started
    and finished; read through cli_record, the record's own reader, never the files;
  - the tickets' history (history.lines, the one shown reader) and questions: tickets made, moved, asked,
    answered, checks run, files added, tasks finished, pull requests and the merge queue;
  - the relay's sent log (relay_view): notices sent to the phone;
  - the sign-in log (signin.log): sign-in lines, wrong codes, people set up or removed.

Only lines this module knows become events (an allow list); any other history line is left out, so a line
nobody wrote words for can never show a raw id or command text. The sentence never holds an id, a command or
a link; ids stay in the machine fields (`id`, `ticket.id`, `data`).

A question's costly answers come from the question's own structure (its action, its card kind), never from
its words: a plain question with an option called "Merge" is not costly, a merge card is.
"""

from __future__ import annotations

import contextlib
import functools
import json
import re
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA = "orch.feed/1"
KINDS = (
    "step",  # a helper's step (a tool, a skill, a connection)
    "file",  # a file a helper wrote, or a file added to a ticket
    "helper",  # a helper started or finished
    "ticket",  # a ticket was made
    "state",  # a ticket moved (Backlog, To do, Working, Waiting, Review, Done, Won't do)
    "question",  # a question asked or answered
    "task",  # a task added or finished
    "test",  # a check ran (passed, failed)
    "pull_request",  # a pull request linked, its checks, merged, left the merge queue
    "phone",  # a notice sent to the phone
    "signin",  # someone signed in (or a wrong code, set up, removed)
)
PRIVATE_KINDS = ("phone", "signin")  # who may see them: the owner's pick (q2 of ORCH-4231)
WHO_KINDS = ("helper", "person", "orch")
MAX_EVENTS = 5000  # per answer; the newest are kept and `more` says some were left out
DEFAULT_SINCE = timedelta(hours=1)
MAX_WINDOW = timedelta(days=7)
OVERLAP = timedelta(minutes=2)  # a follow reads this far back again: a late record line is never lost
POLL_SECONDS = 2.0
PING_SECONDS = 15.0
TEXT_MAX = 160

# Tools of a step that write the files they name (the record has no read/write flag: activity.md "Files").
# The helper tools' file tools, and the file_change mapping of collect_execjson (named "Edit").
_WRITE_TOOLS = frozenset(
    {"write", "edit", "multiedit", "notebookedit", "apply_patch", "str_replace_based_edit_tool"}
)
_READ_TOOLS = frozenset({"read", "notebookread", "view"})
_SEARCH_TOOLS = frozenset({"grep", "glob", "ls", "toolsearch", "search"})
_SHELL_TOOLS = frozenset({"bash", "shell", "exec", "exec_command", "local_shell", "powershell"})
_WEB_TOOLS = frozenset({"webfetch", "websearch", "web_search"})
_HELPER_TOOLS = frozenset({"task", "agent"})
_PLAN_TOOLS = frozenset({"todowrite", "update_plan", "exitplanmode", "enterplanmode"})
_RECORD_KINDS = ("step", "helper.start", "helper.end")  # the rest is in the history already, or private

# The helper tools orch runs (agents/base.json adapters); any other `agent:<name>` is orch or a part of it.


@functools.cache
def _helper_names() -> dict[str, str]:
    """{adapter name: its label} of the built-in helper tools (agents/base.json); core names no tool."""
    try:
        from orch import adapters

        reg = adapters._registry()
    except Exception:  # noqa: BLE001 - no adapter list: every helper is "A helper"
        return {}
    out = {}
    for name, doc in reg.items():
        label = str((doc or {}).get("label") or "")
        if label and "{" not in label:
            out[name.lower()] = label
    return out


_ORCH_NAMES = {
    "orch": "orch",
    "system": "orch",
    "merge-queue": "Merge queue",
    "merge-when-green": "Merge queue",
    "reviewer": "The Reviewer",
    "security-reviewer": "The security review",
    "release-keeper": "Release keeper",
    "dispatcher": "orch",
    "helper-watcher": "orch",
    "relay": "Relay",
    "doctor": "orch",
    "manager": "The manager",
    "orch-manager": "The Manager",
    "dev-expert": "Development expert",
}
_ID_LIKE = re.compile(r"\b(?:t|ws|m|h|r|q|p|pr|ph|rp)_[A-Za-z0-9]{4,}\b|\bc\d{1,4}\b")
_URL = re.compile(r"https?://\S+")
_KEY = re.compile(r"[A-Z][A-Z0-9]{0,9}-\d{1,6}")  # a ticket key people use (WEB-12)
_PR_URL = re.compile(r"https?://github\.com/[^/\s]+/[^/\s]+/pull/(\d+)")
_SIGNIN_WORDS = {
    "signed_in": "{who} signed in",
    "signed_in_recovery": "{who} signed in with a recovery code",
    "wrong_code": "A wrong sign-in code was typed for {who}",
    "wrong_recovery": "A wrong recovery code was typed for {who}",
    "set_up": "{who} set up their sign-in",
    "reset_done": "{who} set up their sign-in again",
    "new_authenticator": "{who} connected a new sign-in app",
    "new_recovery_codes": "{who} made new recovery codes",
    "invited": "{who} was invited",
    "reset": "{who} was sent a new sign-in link",
    "removed": "{who} was removed from the sign-in list",
}
_STATE_WORDS = {
    "open": "Backlog",
    "ready": "To do",
    "active": "Working",
    "waiting": "Waiting",
    "review": "Review",
    "done": "Done",
    "dropped": "Won't do",
}
_CHECKS = {"Passed": "passed", "Failed": "failed", "Running": "are running", "No checks": None}
_MERGE = {
    "Merged": "was merged",
    "Has a conflict": "has a conflict with the main line",
    "Ready to merge": "is ready to merge",
    "Closed": "was closed",
}


class FeedError(ValueError):
    """A request this reader refuses (a time it cannot read, a window too long): the reason in plain words."""


# ---- time -------------------------------------------------------------------------------------------------


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text: str | None, now: datetime | None = None) -> datetime:
    """A time a person types: an ISO time (2026-12-16T09:00:00Z), a span back from now (10m, 2h, 3d) or
    'today' (since midnight here). None: one hour back."""
    now = now or datetime.now(UTC)
    if text is None or not str(text).strip():
        return now - DEFAULT_SINCE
    t = str(text).strip()
    if t.lower() == "today":
        local = now.astimezone()
        return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    if m := re.fullmatch(r"(\d{1,4})\s*(s|m|min|h|d)", t.lower()):
        n, unit = int(m.group(1)), m.group(2)
        step = {"s": timedelta(seconds=1), "m": timedelta(minutes=1), "min": timedelta(minutes=1)}
        return now - n * step.get(unit, timedelta(hours=1) if unit == "h" else timedelta(days=1))
    try:
        value = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        raise FeedError("Give the time like 2026-12-16T09:00:00Z, 10m, 2h, 3d or today.") from None
    return value if value.tzinfo else value.astimezone()


def _when(text) -> datetime | None:
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return datetime.fromtimestamp(text, UTC)
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# ---- words ------------------------------------------------------------------------------------------------


def _cut(text: str, limit: int = TEXT_MAX) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _clean(text: str, limit: int = 90) -> str:
    """Words someone wrote (a question, a task name, an answer) without links or raw ids, cut short."""
    t = _URL.sub("a link", str(text or ""))
    t = _ID_LIKE.sub("", t)
    return _cut(re.sub(r"\s+([,.:;])", r"\1", t), limit)


def _base(path: str) -> str:
    return str(path).rstrip("/").rsplit("/", 1)[-1][:80]


class _Names:
    """Who an actor label is, in words: (kind, name). Built once per read."""

    def __init__(self, root: Path):
        self.root = root
        self._people: dict | None = None
        self._signin: dict | None = None

    def _person_names(self) -> dict:
        if self._people is None:
            self._people = {}
            with contextlib.suppress(Exception):
                from orch import people

                doc = people.load(self.root)
                for p in (doc or {}).get("people") or []:
                    if isinstance(p, dict) and isinstance(p.get("id"), str):
                        self._people[p["id"]] = str(p.get("name") or "")
            with contextlib.suppress(Exception):
                from orch import personid

                self._people.update(personid.names(self.root))
        return self._people

    def signin_name(self, pid) -> str:
        if self._signin is None:
            self._signin = {}
            with contextlib.suppress(Exception):
                from orch import signin

                for p in signin.people(self.root):
                    if isinstance(p, dict) and isinstance(p.get("id"), str):
                        self._signin[p["id"]] = str(p.get("name") or "")
        return self._signin.get(pid) or "Someone"

    def who(self, by, ticket: dict | None = None) -> dict:
        b = str(by or "").strip()
        if b.startswith("human:"):
            raw = b[6:]
            known = self._person_names().get(raw)
            if known:
                return {"kind": "person", "name": _cut(known, 60)}
            if _ID_LIKE.search(raw) or "." in raw:  # an id nobody here has a name for (a shared copy)
                return {"kind": "person", "name": "Someone"}
            return {"kind": "person", "name": _cut(raw[:1].upper() + raw[1:], 60) or "Someone"}
        name = b[6:] if b.startswith("agent:") else b
        if m := re.fullmatch(r"relay from (\S+)", name):  # ORCH-3739: the sending workspace by its name
            rel = ((ticket or {}).get("ext") or {}).get("relay") or {}
            if m.group(1).startswith("ph_"):
                return {"kind": "person", "name": "Phone"}
            sender = rel.get("from_name") if rel.get("from") == m.group(1) else None
            return {
                "kind": "orch",
                "name": _cut(sender, 60)
                if isinstance(sender, str) and sender.strip()
                else "Another workspace",
            }
        head = re.split(r"[\s(]", name, maxsplit=1)[0].lower()
        if head in _helper_names():
            return {"kind": "helper", "name": _helper_names()[head]}
        if head in _ORCH_NAMES:
            return {"kind": "orch", "name": _ORCH_NAMES[head]}
        if head in ("unknown", "x", ""):
            return {"kind": "helper", "name": "A helper"}
        return {"kind": "orch", "name": _cut(head.replace("-", " ").capitalize(), 40)}


# ---- costly answers (from the question's structure) --------------------------------------------------------


def costly(q: dict) -> dict | None:
    """Which answers of a question cannot simply be taken back, from its structure alone (never its words):
    {"answers": [<options>] | "all", "why": "<plain sentence>"} or None when every answer is safe.
    An action or a card kind this reader does not know is costly (fail closed)."""
    if not isinstance(q, dict):
        return None
    act = q.get("action")
    if isinstance(act, dict) and act:
        if "merge" in act:
            merge = act.get("merge") if isinstance(act.get("merge"), dict) else {}
            release = bool(merge.get("release")) or bool(act.get("release"))
            return {
                "answers": ["Merge"],
                "why": "It merges a release into the main line." if release else "It merges a pull request.",
            }
        if "add_workspace" in act:
            return {"answers": ["Add"], "why": "It lets another workspace into the chat."}
        if set(act) <= {"start_when"}:
            return None  # starts the ticket's helper later: Undo stops it
        return {"answers": "all", "why": "It starts something that cannot simply be taken back."}
    kind = _card_kind(q)
    if kind == "put_live":
        return {"answers": "all", "why": "It puts something live."}
    if kind == "run_it":
        return {"answers": "all", "why": "It runs something on your behalf."}
    if kind is not None and kind not in _SAFE_CARD_KINDS:
        return {"answers": "all", "why": "Look at the details before you answer."}
    return None


_SAFE_CARD_KINDS = frozenset(
    {
        "question",
        "choice",
        "before_after",
        "pictures",
        "document",
        "result",
        "ideas",
        "changed_words",
        "numbers",
        "test_results",
        "try_yourself",
        "stuck",
    }
)


def _card_kind(q: dict) -> str | None:
    card = q.get("card")
    qkind = q.get("kind") if isinstance(q.get("kind"), str) else None
    if not isinstance(card, dict) and qkind is None:
        return None
    try:
        from orch import cardkinds

        return cardkinds.kind_of(card, question_kind=qkind)
    except Exception:  # noqa: BLE001 - a card this core cannot read: look first (fail closed)
        return "unknown"


# ---- one source each ---------------------------------------------------------------------------------------


def _ticket_ref(t: dict) -> dict:
    return {
        "id": t.get("id"),
        "key": t.get("key") or None,
        "title": _cut(t.get("title") or "", 120),
        "state": t.get("status"),
    }


def _event(eid, at, ticket, who, kind, text, data=None, needs_you=False) -> dict:
    when = _when(at)
    return {
        "id": eid,
        "at": _iso(when) if when else str(at),  # one form for every source: times compare as text
        "ticket": ticket,
        "who": who,
        "kind": kind,
        "text": _cut(text),
        "data": data or {},
        "needs_you": bool(needs_you),
    }


def _step_words(e: dict, helper: str) -> list[tuple[str, str, dict]]:
    """(kind, sentence, data) for one recorded step: the step, then one `file` per file it wrote. Built from
    the tool's class and the file names only, never from the step's text (it can hold a command)."""
    used = e.get("used") if isinstance(e.get("used"), dict) else {}
    ukind, name = used.get("kind"), str(used.get("name") or "")
    low = name.lower()
    files = [f for f in e.get("files") or [] if isinstance(f, str)]
    if not files and (low in _WRITE_TOOLS or low in _READ_TOOLS):
        # a file outside the workspace is not in `files` (activity.md); a file tool line is "<Tool> <name>":
        # a plain file name is taken from it, anything else (a path, a command) never
        m = re.fullmatch(re.escape(name) + r" ([\w][\w.-]{0,78}\.[A-Za-z0-9]{1,8})", str(e.get("text") or ""))
        if m and not _ID_LIKE.search(m.group(1)):
            files = [m.group(1)]
    first = _base(files[0]) if files else ""
    out: list[tuple[str, str, dict]] = []
    if ukind == "skill":
        out.append(("step", f"{helper} used the {_cut(name, 40)} skill", {"tool": "skill"}))
    elif ukind == "mcp":
        out.append(("step", f"{helper} used the connection {_cut(name, 40)}", {"tool": "connection"}))
    elif low in _WRITE_TOOLS:
        what = first or "a file"
        more = f" and {len(files) - 1} more" if len(files) > 1 else ""
        verb = "wrote" if low == "write" else "edited"
        out.append(("step", f"{helper} {verb} {what}{more}", {"tool": "write"}))
        for f in files:
            out.append(("file", f"{helper} {verb} {_base(f)}", {"name": _base(f), "how": "written"}))
    elif low in _READ_TOOLS:
        out.append(("step", f"{helper} read {first}" if first else f"{helper} read a file", {"tool": "read"}))
    elif low in _SEARCH_TOOLS:
        out.append(("step", f"{helper} searched the files", {"tool": "search"}))
    elif low in _SHELL_TOOLS:
        out.append(("step", f"{helper} ran a command", {"tool": "command"}))
    elif low in _WEB_TOOLS:
        out.append(("step", f"{helper} looked something up on the web", {"tool": "web"}))
    elif low in _HELPER_TOOLS:
        out.append(("step", f"{helper} gave work to a helper", {"tool": "helper"}))
    elif low in _PLAN_TOOLS:
        out.append(("step", f"{helper} updated its plan", {"tool": "plan"}))
    else:
        out.append(("step", f"{helper} took a step", {"tool": "other"}))
    return out


def _record_events(root: Path, since: datetime, tickets_by_id: Callable[[str], dict | None]) -> list[dict]:
    from orch import cli_record

    out: list[dict] = []
    seen: set[tuple] = set()
    for e in cli_record.events_since(root, since):
        if e.get("kind") not in _RECORD_KINDS:
            continue
        at = _when(e.get("at"))
        if at is None or at < since:
            continue
        key = (e.get("run"), e.get("id"), e.get("kind"))
        if key in seen:  # a hook line and the log line of the same call: one step
            continue
        seen.add(key)
        t = tickets_by_id(e.get("ticket")) if e.get("ticket") else None
        ref = _ticket_ref(t) if t else None
        helper = _helper_names().get(str(e.get("harness") or "").lower(), "A helper")
        if e.get("agent") not in (None, "main"):
            helper = f"{helper}'s helper"
        who = {"kind": "helper", "name": helper}
        base_id = f"r:{e.get('run')}:{e.get('seq')}"
        if e["kind"] == "step":
            for n, (kind, text, data) in enumerate(_step_words(e, helper)):
                out.append(
                    _event(base_id if n == 0 else f"{base_id}:{n}", e["at"], ref, who, kind, text, data)
                )
        elif e["kind"] == "helper.start":
            out.append(_event(base_id, e["at"], ref, who, "helper", f"{helper} started", {"how": "started"}))
        else:
            out.append(
                _event(base_id, e["at"], ref, who, "helper", f"{helper} finished", {"how": "finished"})
            )
    return out


def _task_name(t: dict, cid: str) -> str:
    item = next((c for c in t.get("checklist") or [] if isinstance(c, dict) and c.get("id") == cid), None)
    return _clean(item.get("text"), 80) if item and item.get("text") else "a task"


def _question(t: dict, qid: str) -> dict | None:
    return next((q for q in t.get("questions") or [] if isinstance(q, dict) and q.get("id") == qid), None)


def _pr_words(text: str, say: str) -> tuple[str, dict] | None:
    """A pull-request line of the pull-requests add-on or the merge queue, in words; None to leave it out."""
    if m := re.fullmatch(r"pull-requests refresh: checks (.+?) -> (.+)", text):
        word = _CHECKS.get(m.group(2).strip())
        return (f"The checks {word}", {"checks": m.group(2).strip()}) if word else None
    if m := re.fullmatch(r"pull-requests refresh: merge (.+?) -> (.+)", text):
        word = _MERGE.get(m.group(2).strip())
        return (f"The pull request {word}", {"merge": m.group(2).strip()}) if word else None
    if m := re.match(r"Merged (\S+) with the group", text):
        n = _PR_URL.match(m.group(1))
        return (
            f"The merge queue merged pull request #{n.group(1)}"
            if n
            else "The merge queue merged a pull request",
            {"merge": "Merged", "number": int(n.group(1)) if n else None},
        )
    if m := re.match(r"Checks of (\S+) failed", text):
        n = _PR_URL.match(m.group(1))
        return (
            f"The checks of pull request #{n.group(1)} failed"
            if n
            else "The checks of a pull request failed",
            {"checks": "Failed", "number": int(n.group(1)) if n else None},
        )
    if m := re.match(r"(\S+) left the merge queue", text):
        n = _PR_URL.match(m.group(1))
        return (
            f"Pull request #{n.group(1)} left the merge queue"
            if n
            else "A pull request left the merge queue",
            {"queue": "left", "number": int(n.group(1)) if n else None},
        )
    if m := re.fullmatch(r"Added (?:link|reference) (\S+)", text):
        n = _PR_URL.fullmatch(m.group(1))
        return (
            (f"{say} linked pull request #{n.group(1)}", {"linked": True, "number": int(n.group(1))})
            if n
            else None
        )
    return None


# what a helper's Done writes when it goes to Review (tickets_status.py, finish target); a draft's reason may follow
_SENT_TO_REVIEW = re.compile(r"agent:.+? finished the work and sent it to Review(?:: .+)?")
_PATCHED_TO_REVIEW = re.compile(r"Patched [a-z_, ]+? \(status \w+ -> review\)")


def _told_by_patch(lines: list, n: int) -> bool:
    """Line n says a helper sent its ticket to Review, and the same write (a patch of the status) also wrote
    "Patched ... (status a -> review)": that line is the event, so the move shows once."""
    line = lines[n]
    at = _when(line.get("at"))
    if at is None or not _SENT_TO_REVIEW.fullmatch(str(line.get("text") or "").strip()):
        return False
    for x in lines[n + 1 :]:
        then = _when(x.get("at")) if isinstance(x, dict) else None
        if then is None or abs(then - at) > timedelta(seconds=2):
            return False
        if x.get("by") == line.get("by") and _PATCHED_TO_REVIEW.fullmatch(str(x.get("text") or "")):
            return True
    return False


def _history_event(t: dict, line: dict, n: int, names: _Names) -> dict | None:
    """One history line as an event, or None when this reader has no words for it (left out)."""
    text = str(line.get("text") or "").strip()
    at = line.get("at")
    if not text or _when(at) is None or line.get("chat_message") is True:
        return None
    who = names.who(line.get("by"), t)
    ref = _ticket_ref(t)
    eid = f"h:{t['id']}:{n}"
    say = who["name"]
    if text == "Created":
        return _event(eid, at, ref, who, "ticket", f"{say} made the ticket", {"how": "made"})
    if m := re.fullmatch(r"Created under (\S+).*", text, re.DOTALL):
        parent = m.group(1) if _KEY.fullmatch(m.group(1)) else "another ticket"
        return _event(
            eid, at, ref, who, "ticket", f"{say} made it as a sub-ticket of {parent}", {"how": "made"}
        )
    status = re.fullmatch(r"Status (\w+) -> (\w+)", text) or re.fullmatch(
        r"Patched [a-z_, ]+? \(status (\w+) -> (\w+)\)", text
    )
    if status:
        a, b = status.group(1), status.group(2)
        word = _STATE_WORDS.get(b, b)
        return _event(eid, at, ref, who, "state", f"{say} moved it to {word}", {"from": a, "to": b})
    if _SENT_TO_REVIEW.fullmatch(text):
        moved = line.get("moved") if isinstance(line.get("moved"), dict) else {}
        # None: a line from before ORCH-5448, or no state this reader knows
        a = next((x for x in _STATE_WORDS if x == moved.get("from")), None)
        if a == "review":  # Done said again on a ticket already in Review: nothing moved
            return None
        words = f"{say} moved it to {_STATE_WORDS['review']}"
        return _event(eid, at, ref, who, "state", words, {"from": a, "to": "review"})
    if m := re.fullmatch(r"Asked (q\d+)(?:, waiting)?", text):  # without: asked in Prepare, still in Backlog
        q = _question(t, m.group(1)) or {}
        open_now = q.get("answer") is None and bool(q)
        words = _clean(q.get("text"), 110) if q.get("text") else ""
        data = {"q": m.group(1), "asked": True, "open": open_now, "costly": costly(q)}
        if isinstance(q.get("options"), list):
            data["options"] = [_clean(o, 60) for o in q["options"] if isinstance(o, str)][:8]
        return _event(
            eid,
            at,
            ref,
            who,
            "question",
            f"{say} asked: {words}" if words else f"{say} asked a question",
            data,
            open_now,
        )
    if m := re.fullmatch(r"Answered (q\d+): (.*)", text, re.DOTALL):
        q = _question(t, m.group(1)) or {}
        given = m.group(2).strip()
        options = [o for o in q.get("options") or [] if isinstance(o, str)]
        picked = next((o for o in options if o.casefold() == given.casefold()), None)
        words = f"{say} answered: {_clean(picked, 80)}" if picked else f"{say} answered in their own words"
        return _event(
            eid,
            at,
            ref,
            who,
            "question",
            words,
            {"q": m.group(1), "asked": False, "answer": _clean(picked, 80) if picked else None},
        )
    if m := re.fullmatch(r"Recorded a check run for (c\d+)(?: \(exit (\d+)\))?", text):
        task = _task_name(t, m.group(1))
        if m.group(2) is None:
            return _event(eid, at, ref, who, "test", f"{say} ran a check for {task}", {"passed": None})
        ok = m.group(2) == "0"
        return _event(
            eid,
            at,
            ref,
            who,
            "test",
            f"{say} ran a check for {task}: {'passed' if ok else 'failed'}",
            {"passed": ok},
        )
    if m := re.fullmatch(r"Check (c\d+) done", text):
        return _event(
            eid, at, ref, who, "task", f"{say} finished a task: {_task_name(t, m.group(1))}", {"how": "done"}
        )
    if m := re.fullmatch(r"Added check (c\d+)", text):
        return _event(
            eid, at, ref, who, "task", f"{say} added a task: {_task_name(t, m.group(1))}", {"how": "added"}
        )
    # "Attached ..." is also how people log by hand: only a file name with its type counts
    if text.startswith("Added file ") or re.fullmatch(r"Attached [^/\\\n]+\.[A-Za-z0-9_-]{1,16}", text):
        name = _base(text.removeprefix("Added file ").removeprefix("Attached ").strip())
        if name and not _ID_LIKE.fullmatch(name):
            return _event(
                eid,
                at,
                ref,
                who,
                "file",
                f"{say} added the file {_cut(name, 80)}",
                {"name": name, "how": "added"},
            )
        return None
    if (m := re.fullmatch(r"(\w+) started", text)) and m.group(1) in _helper_names().values():
        return _event(
            eid,
            at,
            ref,
            {"kind": "helper", "name": m.group(1)},
            "helper",
            f"{m.group(1)} started",
            {"how": "started"},
        )
    if pr := _pr_words(text, say):
        words, data = pr
        return _event(eid, at, ref, who, "pull_request", words, data)
    return None


def _history_events(
    root: Path, since: datetime, loaded: dict[str, dict], names: _Names, skip_by: str | None = None
) -> list[dict]:
    from orch import history

    out = []
    for t in loaded.values():
        lines = history.lines(root, t)
        for n, line in enumerate(lines):
            if not isinstance(line, dict):
                continue
            at = _when(line.get("at"))
            if at is None or at < since or _told_by_patch(lines, n):
                continue
            if skip_by is not None and line.get("by") == skip_by:
                continue
            ev = _history_event(t, line, n, names)
            if ev is not None:
                out.append(ev)
    return out


def _phone_events(root: Path, since: datetime, tickets_by_id) -> list[dict]:
    from orch import relay_view

    out = []
    with contextlib.suppress(Exception):
        for e in relay_view._sent(root):
            if e.get("to") != "phones" or not isinstance(e.get("id"), str):
                continue
            at = _when(e.get("at"))
            if at is None or at < since:
                continue
            t = tickets_by_id(e.get("ticket")) if isinstance(e.get("ticket"), str) else None
            # the phone's own words, already cut and value-hidden when they were sent (relay_view.record_sent)
            said = e.get("preview") if isinstance(e.get("preview"), str) else ""
            asked = e.get("type") == "question"
            text = "orch sent a question to the phone" if asked else "orch sent a notice to the phone"
            if said.strip():
                text += f": {_clean(said, 100)}"
            out.append(
                _event(
                    f"p:{e.get('id')}",
                    _iso(at),
                    _ticket_ref(t) if t else None,
                    {"kind": "orch", "name": "orch"},
                    "phone",
                    text,
                    {"type": e.get("type"), "about": "owner"},
                )
            )
    return out


def _signin_id(seen: dict[str, int], at: datetime, e: dict, pid) -> str:
    """s:<time>:<what>:<person>, and :2, :3 ... for the same line again in the same second (wrong codes)."""
    base = f"s:{int(at.timestamp())}:{e.get('what')}:{pid or '-'}"
    seen[base] = seen.get(base, 0) + 1
    return base if seen[base] == 1 else f"{base}:{seen[base]}"


def _signin_events(root: Path, since: datetime, names: _Names) -> list[dict]:
    out = []
    with contextlib.suppress(Exception):
        from orch import signin

        log = signin.log(root, limit=200)
        seen: dict[str, int] = {}
        for e in reversed(log):  # oldest first
            words = _SIGNIN_WORDS.get(str(e.get("what")))
            at = _when(e.get("at"))
            if not words or at is None or at < since:
                continue
            pid = e.get("person")
            name = names.signin_name(pid)
            text = words.format(who=name)
            if e.get("device") and str(e.get("what")).startswith("signed_in"):
                text += f" on {_clean(e['device'], 40)}"
            kind = (
                "person"
                if str(e.get("what")).startswith(("signed_in", "set_up", "reset_done", "new_"))
                else "orch"
            )
            out.append(
                _event(
                    _signin_id(seen, at, e, pid),
                    _iso(at),
                    None,
                    {"kind": kind, "name": name if kind == "person" else "orch"},
                    "signin",
                    text,
                    {"what": e.get("what"), "about": pid},
                )
            )
    return out


# ---- the reader --------------------------------------------------------------------------------------------


def _changed_tickets(root: Path, since: datetime) -> dict[str, dict]:
    """The tickets with a history line since then, read in full (the index says which, ORCH-1622)."""
    from orch import ticketindex

    ids = []
    for r in ticketindex.rows(root, include_hidden=False):
        last = _when(r.get("last_at")) or _when(r.get("updated_at"))
        if last is not None and last >= since:
            ids.append(r["id"])
    return ticketindex.load(root, ids)


def changes(root: Path, since: datetime, *, skip_by: str) -> list[dict]:
    """The events from the tickets' history alone since `since`, without the lines `skip_by` wrote (the
    Manager never wakes itself, ORCH-4694)."""
    return _history_events(root, since, _changed_tickets(root, since), _Names(root), skip_by)


def read(
    root: Path,
    since: datetime,
    *,
    ticket: str | None = None,
    private: bool = True,
    person: str | None = None,
    now: datetime | None = None,
) -> dict:
    """The events since `since`, oldest first: {"schema", "since", "until", "events", "more"}.
    private: the phone and sign-in lines are in it (the owner's view); person: a sign-in id whose own sign-in
    lines are in it even when private is off."""
    now = now or datetime.now(UTC)
    if since > now:
        since = now
    if now - since > MAX_WINDOW + timedelta(minutes=1):
        raise FeedError("Ask for at most the last 7 days.")
    since = max(since, now - MAX_WINDOW)  # "7d" asked a moment ago is still 7 days
    names = _Names(root)
    loaded = _changed_tickets(root, since)
    cache: dict[str, dict | None] = dict(loaded)

    def by_id(tid):
        if not isinstance(tid, str) or not tid.startswith("t_"):
            return None
        if tid not in cache:
            from orch import ticketindex

            cache[tid] = ticketindex.load(root, [tid]).get(tid)
        return cache[tid]

    events = _history_events(root, since, loaded, names)
    events += _record_events(root, since, by_id)
    events += _phone_events(root, since, by_id)
    events += _signin_events(root, since, names)
    until = _iso(now)
    events = [e for e in events if e["at"] <= until and _visible(e, private, person)]
    if ticket:
        events = [e for e in events if e["ticket"] and ticket in (e["ticket"]["id"], e["ticket"].get("key"))]
    events.sort(key=lambda e: (e["at"], e["id"]))
    more = len(events) > MAX_EVENTS
    if more:
        events = events[-MAX_EVENTS:]
    return {"schema": SCHEMA, "since": _iso(since), "until": _iso(now), "events": events, "more": more}


def _visible(e: dict, private: bool, person: str | None) -> bool:
    if e["kind"] not in PRIVATE_KINDS or private:
        return True
    return bool(person) and e["kind"] == "signin" and e["data"].get("about") == person


def follow(
    root: Path,
    since: datetime,
    *,
    ticket: str | None = None,
    private: bool = True,
    person: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    stop: Callable[[], bool] = lambda: False,
) -> Iterator[dict]:
    """The events since `since`, then each new one as it comes: {"type": "event", "event"} items, and a
    {"type": "ping", "at"} when nothing came for 15 s. Each round reads OVERLAP back again and sends only what
    it did not send yet (by id), so a line written late is sent late, never lost and never twice."""
    sent: dict[str, datetime] = {}
    start = since
    last_ping = clock()
    while not stop():
        t_now = now()
        window_from = max(start, t_now - MAX_WINDOW + OVERLAP)
        answer = read(root, window_from, ticket=ticket, private=private, person=person, now=t_now)
        fresh = [e for e in answer["events"] if e["id"] not in sent]
        for e in fresh:
            sent[e["id"]] = _when(e["at"]) or t_now
            yield {"type": "event", "event": e}
        if fresh:
            last_ping = clock()
        elif clock() - last_ping >= PING_SECONDS:
            last_ping = clock()
            yield {"type": "ping", "at": _iso(t_now)}
        start = max(since, t_now - OVERLAP)
        for k in [k for k, at in sent.items() if at < start - OVERLAP]:
            sent.pop(k)  # older than any window will read again
        sleep(POLL_SECONDS)


def line(e: dict) -> str:
    """One event as a line a person reads in the terminal: time, ticket, who, sentence."""
    at = _when(e["at"])
    stamp = at.astimezone().strftime("%H:%M") if at else "--:--"
    key = (e.get("ticket") or {}).get("key") or ""
    mark = "  (needs you)" if e.get("needs_you") else ""
    return f"{stamp}  {key:<10} {e['text']}{mark}"


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


__all__ = ["KINDS", "SCHEMA", "FeedError", "costly", "follow", "line", "parse_time", "read"]
