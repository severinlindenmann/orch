"""The Reviewer (`orch review tend`, ORCH-77): accepts small finished work for the owner.

Owner rule (16 Nov 2026): bugs and small changes are accepted for him; bigger changes (look, words, workflow,
concept, technical) wait for his answer. A program decides from facts, never a model:

- **Accept for you** (Review -> Done) when every task is done with evidence, every part of Done when has a
  task, no question waits, every linked pull request is merged with its checks green, and the change is
  small by its files (`size_reasons`), and the ticket's kind is one the workspace lists
  (`workflow.reviewer_kinds`, default bugs; ORCH-645). A ticket without a kind (made before kinds)
  counts as a small bug.
- **Draft, mockup or design** (kind `draft` or a draft card, ORCH-3520): never accepted, but checked: the
  owner's pick is built (pictures after it), pull requests merged green, every step has evidence, a follow-up
  the helper promised has its ticket and is finished. Missing: sent back once. All there: left for the owner
  as "ready for you to accept" with what was checked (no "not sure" card).
- **Leave it for you** when a ticket's kind is not listed, or when the change is not small, there is no
  pull request to check, a part of Done when has no task (ORCH-220: a missing link is a question for you,
  not work for a helper), or it was already sent back once. One line in the history says why.
- **Send it back to the helper** when work is missing (a pull request not merged, checks not green, a task
  without evidence). Once per ticket: reviews never loop (R4.5).

It also answers small, routine questions for the owner (ORCH-176, `answer_routine`): a plain question with
the helper's recommended option, open 30 minutes, that names no concept, words, look, money, production or
anything that cannot be undone. A word hit leaves it for the owner (fail safe). Its own switch, which only a
person turns on: `workflow.reviewer_answers`.

Off until the owner turns it on (`orch config set workflow.reviewer on`). Nothing happens while automation is
paused. Each ticket is decided once per change: the state file remembers the ticket's revision after the
decision, so a quiet ticket gets no second line. No AI call: orch runs the pass by
itself (ownpasses), or a repeating script does.
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from orch import brake, config, ghmerge, history, mergequeue, ownerpick, pictures, runs, tickets
from orch.errors import Refused

BY = tickets.REVIEWER
MAX_FILES = 10  # changed files, tests not counted
MAX_LINES = 300  # changed lines, tests not counted
STATE_MAX = 256 * 1024
DIFF_MAX = 2 * 1024 * 1024

# What a changed file is, by its path (the first match wins in this order: a test is never "look").
# Tests: only real test folders (at the top, or one or two levels down).
TEST = re.compile(r"^(e2e|tests?|[^/]+/tests?|[^/]+/[^/]+/tests?)/")  # a test name in a source folder is code
# What may leave the machine (manager, 16 Nov: a green PR still let a password in a picture through): the
# secret check and scan and what they read with, sign-in and session code, sync, the contracts. Never small.
SECURITY = re.compile(
    r"^contracts/|(^|/)(secretscan|secretfields|secretrun|cli_secret|keystore|phone_view|phone_results|pagelaunch)\.py$"
    r"|(^|/)[^/]*(session|signin|sign_in|login|auth)[^/]*\.py$|(^|/)orch_ui/origin\.py$"
    r"|(^|/)sync[^/]*\.py$|^workspace-addons/sync/"
)
STRUCTURE = re.compile(
    r"^\.github/|^[A-Z][A-Z_]*\.md$|(^|/)AGENTS\.md$|\.schema\.json$|^(relay|publish)/"
    r"|(^|/)(relay|publish)[^/]*\.py$|(^|/)install\.(sh|ps1)$|(^|/)(pyproject\.toml|uv\.lock|Cargo\.(toml|lock)"
    r"|package(-lock)?\.json|Dockerfile)$|\.ya?ml$"
)
LOOK = re.compile(
    r"\.(css|html?|png|jpe?g|gif|svg|webp|ico|[cm]?js|jsx|tsx|vue|swift|kt|xib|storyboard)$"
    r"|(^|/)(static|mockup|web|templates|mobile|assets)/"
)
WORDS = re.compile(r"\.(md|txt|rst)$|(^|/)(skills|docs)/|wording")
# In an added line of code (not a test): a new command or setting, or words a person reads.
NEW_CONCEPT = re.compile(r"\b(add_parser|add_argument|set_key|file_switch)\(")
WORDS_IN_CODE = re.compile(r"""(["'])(?=[^"'\n]*[A-Za-z]+ [A-Za-z]+ [A-Za-z]+)[^"'\n]*\1""")
KIND_TEXT = {
    "security": "security: needs a second look",
    "structure": "changes rules, checks, relay, publish or how orch is installed",
    "look": "changes how a page looks",
    "words": "changes words people read",
    "concept": "adds a command or a setting",
    "other": "changes code the Reviewer cannot read (not Python)",
}


# ORCH-1717: the one short reason Home shows for a ticket the Reviewer left for the person, from the
# Reviewer's own words (`left`, which keeps the counts for the ticket page and the phone). Most telling first.
PLAIN_LEFT = (
    ("sent back once already", "It was sent back once and work is still missing."),
    ("security:", "It touches security."),
    (KIND_TEXT["structure"], "It changes how orch runs or is installed."),
    (KIND_TEXT["concept"], "It adds a command or a setting."),
    ("too big for a small fix", "It is a big change."),
    (KIND_TEXT["look"], "It changes how a page looks."),
    (KIND_TEXT["words"], "It changes words people read."),
    (KIND_TEXT["other"], "It is more than a small fix."),
    ("Done when part", "A part of Done when has no task."),
    ("no pull request to check", "There is no pull request to check."),
)
PLAIN_MAX = 120

# ORCH-3457 (owner 8 Dec, "unclear what is meant"): a ticket the Reviewer left for the person says
# what the person is asked to do, never that the Reviewer "was not sure". Same match order as PLAIN_LEFT.
ASK_LEFT = (
    (
        "sent back once already",
        "Work is still missing: press Keep working and say what, or Close it as it is.",
    ),
    (KIND_TEXT["look"], "Look at the pictures: Close it if it looks right, or press Keep working."),
    (KIND_TEXT["words"], "Read the new words: Close it if they are right, or press Keep working."),
    ("Done when part", "Check the part with no task: Close it if it is there, or press Keep working."),
)
ASK_DEFAULT = "Look at the result: Close it if it is right, or press Keep working."


def ask_left(why: str) -> str:
    """What the person is asked to do with a ticket the Reviewer left for them (ORCH-3457), in plain words."""
    text = " ".join(str(why or "").split())
    for start, ask in ASK_LEFT:
        if any(part.strip().startswith(start) for part in text.split(";")):
            return ask
    return ASK_DEFAULT


def plain_left(why: str) -> str:
    """One short plain sentence for why the Reviewer left a ticket for the person: no counts or limits."""
    text = " ".join(str(why or "").split())
    for start, plain in PLAIN_LEFT:
        if any(part.strip().startswith(start) for part in text.split(";")):
            return plain
    first = text.split("; ")[0].rstrip(". ")
    if not first:
        return ""
    if len(first) > PLAIN_MAX:
        first = first[: PLAIN_MAX - 1].rsplit(" ", 1)[0] + "…"
    return first[:1].upper() + first[1:] + ("" if first.endswith("…") else ".")


def kind_of(path: str) -> str:
    """security | test | structure | look | words | code."""
    for name, rx in (
        ("security", SECURITY),  # first: a security file never hides as a test
        ("test", TEST),
        ("structure", STRUCTURE),
        ("look", LOOK),
        ("words", WORDS),
    ):
        if rx.search(path):
            return name
    return "code"


def _diff_added(diff: str) -> dict[str, list[str]]:
    """Added lines per file from a unified diff."""
    out: dict[str, list[str]] = {}
    path = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            p = line[4:].strip()
            path = p[2:] if p.startswith("b/") else None
        elif path and line.startswith("+") and not line.startswith("+++"):
            out.setdefault(path, []).append(line[1:])
    return out


def _words_line(line: str) -> bool:
    s = line.strip()
    if not s or s.startswith(("#", '"""', "'''", 'r"""')):
        return False
    return WORDS_IN_CODE.search(s) is not None


def size_reasons(files: list[dict], added: dict[str, list[str]] | None = None) -> tuple[list[str], dict]:
    """Why a change is NOT small ([] = small), and the counts {files, lines} without tests. files: [{path,
    additions, deletions}]; added: the added lines per file (from the diff), for words and new commands in
    code."""
    counts = {"security": 0, "look": 0, "words": 0, "structure": 0, "concept": 0, "other": 0}
    n_files = n_lines = all_files = all_lines = 0
    for f in files:
        path = str(f.get("path") or "")
        kind = kind_of(path)
        all_files += 1
        all_lines += int(f.get("additions") or 0) + int(f.get("deletions") or 0)
        if kind == "test":
            continue
        n_files += 1
        n_lines += int(f.get("additions") or 0) + int(f.get("deletions") or 0)
        if kind in counts:
            counts[kind] += 1
        elif not path.endswith(".py"):
            counts["other"] += 1  # only Python is read line by line; anything else waits for the owner
        elif added is not None:
            lines = added.get(path, [])
            if any(NEW_CONCEPT.search(x) for x in lines):
                counts["concept"] += 1
            elif any(_words_line(x) for x in lines):
                counts["words"] += 1
    why = [f"{KIND_TEXT[k]} ({n} {'file' if n == 1 else 'files'})" for k, n in counts.items() if n]
    if n_files > MAX_FILES or n_lines > MAX_LINES:
        why.append(
            f"too big for a small fix ({n_files} files, {n_lines} lines; "
            f"small is {MAX_FILES} and {MAX_LINES})"
        )
    return why, {"files": n_files, "lines": n_lines, "all_files": all_files, "all_lines": all_lines}


# ------------------------------------------------------------------ facts


def pr_urls(root: Path, ticket: dict) -> list[str]:
    """Every pull request linked to the ticket: references and evidence, in order, once each."""
    from orch import refs

    seen: list[str] = []
    found = [refs.target(r) for _, r in refs.all_refs(root, ticket)]
    for c in ticket.get("checklist") or []:
        for e in c.get("evidence") or [] if isinstance(c, dict) else []:
            if isinstance(e, dict) and e.get("type") in ("pr", "url"):
                found.append(str(e.get("ref") or ""))
    for u in found:
        m = ghmerge.PR_URL.search(str(u or ""))
        if m and m.group(0) not in seen:
            seen.append(m.group(0))
    return seen


def pr_facts(url: str) -> dict | None:
    """What GitHub says about a pull request, read-only: {url, number, state, green, checks, failed, files,
    added}. None when it cannot be read (no gh, not signed in, no network): the ticket is looked at again
    on the next pass."""
    gh = shutil.which("gh")
    if gh is None:
        return None
    try:
        v = ghmerge._gh_plain(
            gh,
            [
                "pr",
                "view",
                url,
                "--json",
                "number,state,statusCheckRollup,files,mergedAt,baseRefName,headRefName,headRefOid",
            ],
            30,
        )
        data = json.loads(v.stdout) if v.returncode == 0 else None
    except (Refused, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("state"), str):
        return None
    rollup = data.get("statusCheckRollup") if isinstance(data.get("statusCheckRollup"), list) else []
    newest = ghmerge._newest(rollup) if rollup else []
    files = [f for f in data.get("files") or [] if isinstance(f, dict)]
    facts = {
        "url": url,
        "number": data.get("number"),
        "state": data["state"],
        "green": ghmerge.passed(rollup),
        "checks": len(newest),
        "failed": sum(1 for c in newest if not ghmerge.passed([c])),
        "files": files,
        "merged_at": data.get("mergedAt") if isinstance(data.get("mergedAt"), str) else None,
        "added": None,
        "head": data.get("headRefOid") if isinstance(data.get("headRefOid"), str) else None,
        # ORCH-1835: a release from develop into main, which only the owner merges: never this ticket's change
        "release": data.get("baseRefName") == ghmerge.RELEASE_INTO
        and str(data.get("headRefName") or "").startswith(ghmerge.RELEASE_PREFIX),
    }
    code = [f for f in files if str(f.get("path", "")).endswith(".py") and kind_of(str(f["path"])) == "code"]
    if data["state"] == "MERGED" and code and not facts["release"]:
        try:
            d = ghmerge._gh_plain(gh, ["pr", "diff", url], 30)
        except Refused:
            return None
        if d.returncode != 0 or len(d.stdout) > DIFF_MAX:
            return None
        facts["added"] = _diff_added(d.stdout)
    if data["state"] == "MERGED" and not facts["green"] and not facts["release"]:
        inside = _merged_inside(gh, url, str(data.get("headRefOid") or ""), data.get("baseRefName"))
        if inside is None:
            return None
        facts["inside"] = inside
    return facts


def _merged_inside(gh: str, url: str, head: str, base: str | None) -> list[str] | None:
    """The other merged pull requests that brought this one's last commit into the same base branch (#6866:
    GitHub marks a pull request merged when another one contains it). [] when it was merged by itself, None
    when GitHub could not be read."""
    if not head:
        return []
    repo = url.split("github.com/", 1)[1].split("/pull/", 1)[0]
    try:
        got = ghmerge._gh_plain(gh, ["api", f"repos/{repo}/commits/{head}/pulls"], 30)
        rows = json.loads(got.stdout) if got.returncode == 0 else None
    except (Refused, ValueError):
        return None
    if not isinstance(rows, list):
        return None
    urls = [
        str(r.get("html_url") or "")
        for r in rows
        if isinstance(r, dict) and r.get("merged_at") and (r.get("base") or {}).get("ref") == base
    ]
    if url.lower() in (u.lower() for u in urls):
        return []
    return [u for u in urls if ghmerge.PR_URL.fullmatch(u)]


def _red_inside(f: dict, facts: list[dict]) -> str | None:
    """Whose checks count for a merged pull request that is not green itself. None: its own. "": those of a
    linked, merged and green one it was merged inside. Else why the person looks: that one is not linked."""
    inside = f.get("inside") or []
    names = {u.lower() for u in inside}
    linked = [
        g for g in facts if g is not f and not g.get("release") and str(g.get("url") or "").lower() in names
    ]
    if any(g["state"] == "MERGED" and g["green"] is True for g in linked):
        return ""
    if linked or not inside:
        return None  # a red one excuses nothing, so two red ones never excuse each other
    return (
        f"pull request #{f['number']} was merged inside pull request #{inside[0].rsplit('/', 1)[1]}, "
        "which is not linked here, so its checks were not looked at."
    )


# ------------------------------------------------------------------ the rule


def _n(text: str, n: int) -> str:
    return f"{n} {text}" if n == 1 else f"{n} {text}s"


_SKIP = {
    "with",
    "that",
    "this",
    "from",
    "when",
    "have",
    "does",
    "must",
    "only",
    "then",
    "them",
    "into",
    "also",
}


def _words(text: str) -> list[str]:
    return list(dict.fromkeys(w for w in tickets.norm_words(text).split() if len(w) >= 4 and w not in _SKIP))


def part_match(part: str, items: list[dict]) -> tuple[list[str], list[str]]:
    """(words looked for, words found) for one Done when part: its longer words against the title, covers,
    proofs and one-line results of the finished tasks."""
    seen: set[str] = set()
    for c in items:
        if c.get("done") and c.get("evidence"):
            bits = [c.get("text"), c.get("covers"), *(c.get("proves") or [])]
            for e in c["evidence"]:
                if isinstance(e, dict):
                    bits += [
                        e.get("summary"),
                        e.get("title"),
                        e.get("ref") if e.get("type") == "note" else None,
                    ]
            seen.update(_words(" ".join(b for b in bits if isinstance(b, str))))
    want = _words(part)
    return want, [w for w in want if w in seen]


def review_result(root: Path | None, ticket: dict) -> dict | None:
    """ORCH-826 (owner: "they should rather highlight if something is not good for me to check and not what
    is good"): the result of a review ticket orch made itself (a security review of a pull request, the
    Reviewer's second look), {"ok", "line", "what"}, or None (not one, or no result yet). An ok is accepted
    for the owner like a small fix; a problem stays on the owner's list and its card leads with it."""
    from orch import lookreview, secreview  # here: both read run files, and lookreview imports this module

    for get in (secreview.ticket_result, lookreview.ticket_result):
        try:
            got = get(root, ticket)
        except (OSError, ValueError, KeyError, TypeError, Refused):
            got = None
        if got is not None:
            got["line"] = " ".join(str(got.get("line") or "").split())[:300] or "no details given"
            return got


# A High or Medium finding named anywhere in an ok line keeps it for the person; only "no High/Medium" (and
# the like: "No High or Medium", "no high, no medium") is taken out first; any other mention counts.
_NONE_SEVERE = re.compile(  # only "no high/medium", "no high or medium" and a single "no high" / "no medium"
    r"\bno\s+(high\s*(/|or|and|nor)\s*medium|medium\s*(/|or|and|nor)\s*high|high|medium)\b(?!\s*[:\-\u2013\u2014])",
    re.I,
)
_SEVERE = re.compile(r"\b(high|medium|critical)\b", re.I)


def names_severe(line: str) -> bool:
    return bool(_SEVERE.search(_NONE_SEVERE.sub(" ", str(line or ""))))


def closes_itself(root: Path, ticket: dict, facts_of=None) -> str | None:
    """ORCH-1741 (owner 23 Nov): the reason a ticket in Review is accepted at once, without a card and
    whatever its kind, size or Human review needed, else None:

    - a security review orch made itself with a recorded ok for the commit it read that names no High or
      Medium finding;
    - every linked pull request (at least one) is recorded as merged AND GitHub says so (facts_of, read only
      then: a helper's own `orch ref set --status merged` is never enough), merged after the ticket was made
      with its checks green, and the ticket carries no draft and no question waits (owner, q2: "close it, but
      not drafts or open questions").

    Tasks must still all be finished (accept_for_owner refuses otherwise)."""
    if ticket.get("status") != "review" or ticket.get("general") is True:
        return None
    if ownerpick.carries_draft(ticket) or tickets.kind(ticket) == "draft":
        return None
    if any(isinstance(q, dict) and q.get("answer") is None for q in ticket.get("questions") or []):
        return None
    found = review_result(root, ticket)
    if found is not None:
        if found["ok"] and not names_severe(found["line"]):
            what = found["what"][:1].upper() + found["what"][1:]
            return f"{what} found nothing for you: {found['line']}"
        return None
    urls = pr_urls(root, ticket)
    if not urls:
        return None
    status = {}
    for r in ticket.get("refs") or []:
        m = ghmerge.PR_URL.search(str((r or {}).get("url") or "")) if isinstance(r, dict) else None
        if m:
            status[m.group(0)] = str(r.get("status") or "")
    if any(status.get(u) != "merged" for u in urls):
        return None
    made = _at(ticket.get("created_at"))
    for u in urls:  # the recorded word is only the hint; GitHub decides
        f = (facts_of or pr_facts)(u)
        merged = _at((f or {}).get("merged_at"))
        if not f or f.get("state") != "MERGED" or f.get("green") is not True:
            return None
        if made is not None and (merged is None or merged < made):
            return None
    prs = ", ".join("#" + u.rsplit("/", 1)[-1] for u in urls)
    return f"{'Pull request' if len(urls) == 1 else 'Pull requests'} {prs} merged and nothing else is open."


def close_now(root: Path, tid: str, facts_of=None) -> dict | None:
    """ORCH-1741: accept a ticket that `closes_itself` at once, at the moment it became true (sent to Review,
    merged by the queue, security ok recorded), not on the next pass. Only while the Reviewer is on; it starts
    nothing and spends nothing, so a paused automation does not hold it. The pass checks the same rule again
    (a missed moment is caught there). Never raises; None when nothing was done."""
    try:
        if not config.reviewer_on(root):
            return None
        t = tickets.load(root, tid)
        why = closes_itself(root, t, facts_of)
        if why is None or autoreview_held(root, t):
            return None
        return tickets.accept_for_owner(root, tid, why, if_revision=t.get("revision"))
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return None


def autoreview_held(root: Path, ticket: dict) -> bool:
    """The owner undid a Reviewer verdict on this ticket: it is theirs now."""
    from orch import autoreview

    try:
        return bool(autoreview.held(root, ticket))
    except (OSError, ValueError, KeyError, TypeError):
        return True


def kind_block(root: Path, ticket: dict) -> str | None:
    """ORCH-645: why no automation may accept this ticket by its kind (a draft, an empty list, a kind the
    workspace does not list; no kind counts as a small bug), or None. One check for the Reviewer and its
    second look."""
    kind = tickets.kind(ticket)
    if kind == "draft":
        # one wording for the one reason, also when the ticket carries a draft card (report r-1127-0540-ws-2)
        return ownerpick.LEFT_WHY
    allowed = config.reviewer_kinds(root)
    if not allowed:
        return "this workspace lets the Reviewer accept no kind of work by itself."
    if (kind or "small_bug") not in allowed:
        # ORCH-1835: say who acts (the person) and what the Reviewer takes, never a bare "not accepted"
        names = [tickets.KINDS[k].lower() for k in allowed if k in tickets.KINDS] or [", ".join(allowed)]
        takes = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        return (
            f"you accept {tickets.KINDS[kind or 'small_bug'].lower()} work yourself here; "
            f"the Reviewer only accepts {takes} work by itself (Settings)."
        )
    return None


def release_waits(num: str) -> str:
    """ORCH-1835: why a finished ticket that links an open release pull request (into main) waits for the
    person: only they merge a release, so it is never work missing from the ticket."""
    into = ghmerge.RELEASE_INTO
    return f"release pull request {num} waits for your merge into {into}; the work itself is finished."


def walk_waits(num: str) -> str:
    """ORCH-1835: a release walk recorded as passed whose release pull request is still open: the person's
    merge, the one plain reason on Home, Review and the ticket page."""
    into = ghmerge.RELEASE_INTO
    return f"walk recorded as passed, release pull request {num} waits for your merge into {into}."


def walk_of(root: Path, ticket: dict) -> dict | None:
    """The release walk this ticket is, with its recorded result, or None (never raises)."""
    from orch import releasekeeper

    try:
        return releasekeeper.walk_of(root, ticket)
    except (Refused, OSError, ValueError, TypeError, KeyError):
        return None


def decide(
    root: Path,
    ticket: dict,
    facts: list[dict | None],
    sent_back: int = 0,
    queue: mergequeue.Queue | None = None,
) -> dict:
    """The verdict below, marked kind_block when the ticket's kind keeps every automation away (the second
    look then leaves it too, whatever the verdict's reason)."""
    res = _decide(root, ticket, facts, sent_back, queue or mergequeue.Queue(root))
    if res.get("verdict") == "leave" and kind_block(root, ticket):
        res["kind_block"] = True
    return res


def _decide(
    root: Path, ticket: dict, facts: list[dict | None], sent_back: int, queue: mergequeue.Queue
) -> dict:
    """{"verdict": accept | leave | back | wait, "why": one line}. `facts`: pr_facts per linked pull request
    (None = could not be read: wait, look again next pass). Pure apart from reading the ticket's evidence."""
    items = [c for c in ticket.get("checklist") or [] if isinstance(c, dict) and not c.get("wont_do")]
    proof = tickets.proof_state(ticket, root)
    if ownerpick.carries_draft(ticket) or tickets.kind(ticket) == "draft":
        # ORCH-582/645: never accepted by an automation; ORCH-3520 (owner pick A): checked, then ready
        return draft_check(root, ticket, facts, sent_back, queue, items, proof)
    if tickets.open_questions(ticket):
        return {"verdict": "leave", "why": "a question on this ticket waits for your answer."}
    gaps = [c["text"] for c in items if not c.get("done") or not c.get("evidence")]
    # a part no task links to: with related work in the finished tasks it only gets a note on the accept; with
    # none the ticket is left for the owner with the words looked for (ORCH-220: never sent back for it, a
    # helper run cannot answer whether the work is missing; the owner sends it back when it is).
    unmatched, uncovered = [], []
    for p in proof["uncovered"]:
        want, found = part_match(p, items)
        if want and len(found) * 5 >= len(want) * 2:
            unmatched.append(p)
            continue
        looked = ", ".join(want[:6]) or "none"
        uncovered.append(f"Done when part '{p}' has no task (looked for: {looked})")
    gaps += [
        f"the check on '{c['text']}' failed" for c in items if proof["per_item"].get(c["id"]) == "failed"
    ]
    missing = []
    if gaps:
        missing.append(gaps[0] if len(gaps) == 1 else f"{gaps[0]} (and {len(gaps) - 1} more)")
    # ORCH-1835: a linked release pull request into main (a release walk links it) is the person's merge, not
    # this ticket's change: never "not merged yet", never sized. A release walk is judged by the result its
    # helper recorded for the release's commit: missing goes back, failed and passed are the person's.
    rels = [f for f in facts if f and f.get("release")]
    facts = [f for f in facts if not (f and f.get("release"))]
    release = next((f for f in rels if f["state"] == "OPEN"), None)
    walk = walk_of(root, ticket)
    walked = None
    if walk is not None:
        r, what = walk["result"], f"the {walk['name']} walk of release {walk['n']}"
        if r is None:
            missing.insert(
                0,
                f"{what} has no result recorded "
                f'(orch github release-walk {walk["n"]} {walk["name"]} pass|fail "<one line>" --commit '
                f"{walk.get('commit') or '<sha>'})",
            )
        elif r.get("verdict") == "fail":
            line = " ".join(str(r.get("line") or "").split())[:160] or "no reason given"
            to = f"release pull request #{release['number']}" if release else "the release"
            why = f"{what} failed: {line}; {to} is yours to decide."
            return {"verdict": "leave", "why": why, "owner": True}
        elif release is not None and not missing:
            return {"verdict": "leave", "why": walk_waits(f"#{release['number']}"), "owner": True}
        else:
            walked = what
    found = review_result(root, ticket)
    if found is not None and not missing:  # ORCH-826: orch's own review: only a problem is the owner's
        what = found["what"][:1].upper() + found["what"][1:]
        if found["ok"]:
            return {"verdict": "accept", "why": f"{what} found nothing for you: {found['line']}"}
        return {"verdict": "leave", "why": f"{found['what']} found a problem: {found['line']}", "owner": True}
    if not facts:
        if missing:
            return _back_or_leave("work is missing: " + missing[0], sent_back)
        if release is not None:
            return {"verdict": "leave", "why": release_waits(f"#{release['number']}"), "owner": True}
        merged = [f for f in rels if f["state"] == "MERGED"]
        if walked and merged and not uncovered:
            if blocked := kind_block(root, ticket):
                return {"verdict": "leave", "why": blocked}
            prs = ", ".join(f"#{f['number']}" for f in merged)
            why = f"{walked[:1].upper()}{walked[1:]} is recorded as passed"
            why += f" and release pull request {prs} is merged."
            return {"verdict": "accept", "why": why}
        if walked and rels and not merged:
            return {
                "verdict": "leave",
                "why": f"release pull request #{rels[0]['number']} was closed without merging.",
            }
        if rels and not uncovered and (blocked := kind_block(root, ticket)):
            return {"verdict": "leave", "why": blocked}
        return {"verdict": "leave", "why": "no pull request to check, so you look at it yourself."}
    open_part = None
    if uncovered:
        more = f" (and {len(uncovered) - 1} more)" if len(uncovered) > 1 else ""
        open_part = f"{uncovered[0]}{more}; send it back if that work is missing."
    if any(f is None for f in facts):
        return {"verdict": "wait", "why": "GitHub could not be read; looked at again next time."}
    apart = None
    for f in facts:
        num = f"#{f['number']}"
        made, merged = _at(ticket.get("created_at")), _at(f.get("merged_at"))
        if f["state"] == "MERGED" and made is not None and (merged is None or merged < made):
            return {"verdict": "leave", "why": f"pull request {num} was merged before this ticket was made."}
        if f["state"] == "CLOSED":
            return {"verdict": "leave", "why": f"pull request {num} was closed without merging."}
        if f["state"] != "MERGED" and str(f.get("url") or "").lower() in queue.waiting:
            # ORCH-815: sending it back only starts a helper that can do nothing but wait; the queue merges it
            # or wakes the helper with its reason
            return {
                "verdict": "wait",
                "why": f"pull request {num} is in the merge queue; looked at again later.",
            }
        if f["state"] != "MERGED":
            missing.append(f"pull request {num} is not merged yet")
        elif not f["green"] and (inside := _red_inside(f, facts)) is not None:
            apart = apart or inside
        elif not f["green"]:
            bad = f"{f['failed']} of {f['checks']}" if f["checks"] else "no"
            missing.append(f"checks of pull request {num} were not green when it was merged ({bad} failed)")
    if missing:
        return _back_or_leave("; ".join(missing[:2]), sent_back)
    if apart:
        return {"verdict": "leave", "why": apart}
    if open_part:
        return {"verdict": "leave", "why": open_part}
    blocked = kind_block(root, ticket)  # ORCH-645: which kinds this workspace lets the Reviewer accept
    if blocked:
        return {"verdict": "leave", "why": blocked}
    why: list[str] = []
    files = lines = all_files = all_lines = 0
    for f in facts:
        reasons, counts = size_reasons(f["files"], f["added"])
        why += reasons
        files += counts["files"]
        lines += counts["lines"]
        all_files += counts["all_files"]
        all_lines += counts["all_lines"]
    if not why and (files > MAX_FILES or lines > MAX_LINES):
        why.append(f"too big for a small fix ({files} files, {lines} lines)")
    if why:
        return {"verdict": "leave", "why": "; ".join(dict.fromkeys(why)) + "."}
    prs = ", ".join(f"#{f['number']}" for f in facts)
    done = _first_sentence(ticket.get("summary"))
    what = f"{done} " if done else ""
    return {
        "verdict": "accept",
        "why": (
            f"{what}{'Pull request' if len(facts) == 1 else 'Pull requests'} {prs} "
            f"merged with all checks green, every task has evidence and the change is small "
            f"({_n('file', all_files)}, {_n('line', all_lines)} changed)."
        ),
    }


# ORCH-3520 (owner, 9 Dec: "the reviewer needs to check if the solution was implemented or a follow up ticket
# was done"): a draft ticket is checked like any other, plus the owner's pick: never accepted by the Reviewer
# (ORCH-582), but either sent back once with what is missing or left as ready, with what was checked.
READY = "ready for you to accept: "
IMAGE = re.compile(r"\.(png|jpe?g|gif|webp)$", re.I)
# a helper's words that move part of the work to a later ticket ("the look changes come as a follow-up")
FOLLOW_UP = re.compile(
    r"\b(as|in|for|into|with) an? (separate |later |new |own )?follow[- ]?up\b"
    r"|\b(as|in|into|with) an? (separate|later|new|own) ticket\b|\bfollow[- ]?up ticket\b"
    r"|\blater (ticket|pull request)\b",
    re.I,
)
NEGATED = re.compile(r"\b(no|not|without|never)\b|n't\b", re.I)
TICKET_KEY = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d+\b")
FINISHED = ("review", "done", "dropped")


def _picked(q: dict) -> str | None:
    d = q.get("decision")
    return d.get("picked") if isinstance(d, dict) else None


def last_pick(ticket: dict) -> dict | None:
    """The owner's pick that says what to build: the newest answered choice of drafts; without one the newest
    answered draft card. A later draft card that shows the built result is no new pick (pictures_after)."""
    picks = [
        q
        for q in ownerpick.draft_questions(ticket)
        if q.get("answer") is not None and q.get("taken_back") is None and _at(q.get("answered_at"))
    ]
    picks = [q for q in picks if _picked(q)] or picks
    return max(picks, key=lambda q: _at(q.get("answered_at")) or 0.0) if picks else None


def pick_words(q: dict) -> str:
    """'you picked C on 8 Dec' for a choice, 'you answered Approved on 8 Dec' for a draft card."""
    picked = _picked(q)
    when = _at(q.get("answered_at"))
    day = f" on {datetime.fromtimestamp(when).day} {datetime.fromtimestamp(when):%b}" if when else ""
    if picked:
        return f"you picked {picked}{day}"
    return f"you answered {_one_line(q.get('answer'))[:40]}{day}"


def pictures_after(ticket: dict, since: float, root: Path | None = None) -> int:
    """Pictures of the built result put on the ticket after the pick: on a task or on a later card the helper
    asked (the owner looked at the built result). ORCH-4328: the one picture check decides what is a result,
    so a before picture or the owner's own picture never counts."""
    res = pictures.check(root or Path("."), ticket)
    # the options of a choice card are what the owner picked from, never the built result
    return sum(1 for p in res["results"] if p["from"] != "pick" and (_at(p.get("at")) or 0.0) >= since)


def result_approved(ticket: dict, since: float) -> str:
    """'you approved the built result on 8 Dec' when the owner answered a draft card asked after the pick."""
    later = [
        q
        for q in ownerpick.draft_questions(ticket)
        if (q.get("decision") or {}).get("action") == "approve"
        and q.get("taken_back") is None
        and (_at(q.get("asked_at")) or 0.0) >= since
        and not _picked(q)
    ]
    if not later:
        return ""
    when = _at(later[-1].get("answered_at"))
    day = f" on {datetime.fromtimestamp(when).day} {datetime.fromtimestamp(when):%b}" if when else ""
    return f"you answered {_one_line(later[-1].get('answer'))[:40]} on the built result{day}"


def follow_up_words(ticket: dict, since: float) -> list[str]:
    """What the helper wrote after the pick that moves work to a later ticket: the summary and the steps'
    notes and one-line results (never the card's own 'then', written before the owner picked)."""
    texts = [str(ticket.get("summary") or "")]
    for c in ticket.get("checklist") or []:
        if not isinstance(c, dict):
            continue
        for e in c.get("evidence") or []:
            if isinstance(e, dict) and (_at(e.get("at")) or 0.0) >= since:
                texts += [str(e.get("summary") or "")]
                texts += [str(e.get("ref") or "")] if e.get("type") == "note" else []
    out = []
    for t in texts:
        for sentence in re.split(r"(?<=[.;!?])\s+", " ".join(t.split())):
            if FOLLOW_UP.search(sentence) and not NEGATED.search(sentence):
                out.append(sentence)
    return list(dict.fromkeys(out))


def follow_ups(root: Path, ticket: dict, said: list[str]) -> tuple[list[dict], list[str]]:
    """(the follow-up tickets: sub-tickets and the tickets the words name, the keys named but not found)."""
    all_ = tickets.list_all(root)
    by_key = {str(t.get("key") or "").upper(): t for t in all_ if t.get("key")}
    prefixes = {k.rsplit("-", 1)[0] for k in by_key}  # only this workspace's keys: never UTF-8 or SHA-256
    found = {t["id"]: t for t in tickets.children_of(all_, ticket["id"])}
    unknown = []
    for k in dict.fromkeys(TICKET_KEY.findall(" ".join(said))):
        if k.rsplit("-", 1)[0].upper() not in prefixes:
            continue
        t = by_key.get(k.upper())
        if t is None:
            unknown.append(k)
        elif t["id"] != ticket["id"]:
            found[t["id"]] = t
    return list(found.values()), unknown


def draft_check(
    root: Path,
    ticket: dict,
    facts: list[dict | None],
    sent_back: int,
    queue: mergequeue.Queue,
    items: list[dict],
    proof: dict,
) -> dict:
    """ORCH-3520: a ticket with a draft or of kind draft. Never accepted (only the owner accepts it); sent
    back once when the pick is not built, a pull request is not merged green, a task has no evidence or a
    promised follow-up has no ticket; else left for the owner, "ready" when everything was checked."""
    own = {"owner": True}
    if tickets.open_questions(ticket):
        return {"verdict": "leave", "why": "a question on this ticket waits for your answer.", **own}
    missing = [
        f"the step '{c['text']}' has no evidence" for c in items if not c.get("done") or not c.get("evidence")
    ]
    if any(f is None for f in facts):
        return {"verdict": "wait", "why": "GitHub could not be read; looked at again next time."}
    apart = None
    for f in facts:
        if f.get("release"):
            continue
        num = f"#{f['number']}"
        if f["state"] == "CLOSED":
            return {"verdict": "leave", "why": f"pull request {num} was closed without merging.", **own}
        if f["state"] != "MERGED" and str(f.get("url") or "").lower() in queue.waiting:
            return {
                "verdict": "wait",
                "why": f"pull request {num} is in the merge queue; looked at again later.",
            }
        if f["state"] != "MERGED":
            missing.append(f"pull request {num} is not merged yet")
        elif not f["green"] and (inside := _red_inside(f, facts)) is not None:
            apart = apart or inside
        elif not f["green"]:
            missing.append(f"checks of pull request {num} were not green when it was merged")
    pick = last_pick(ticket)
    prs = [f"#{f['number']}" for f in facts if not f.get("release")]
    if pick is None and not prs and not missing:  # nothing the Reviewer can check: the owner looks
        return {"verdict": "leave", "why": ownerpick.LEFT_WHY, **own}
    since = _at(pick.get("answered_at")) if pick else None
    shown = pictures_after(ticket, since, root) if since else 0
    # ORCH-3588: a pick between written plans whose build is in sub-tickets needs no pictures; only a pick
    # of a card that showed pictures or pages does
    if pick and not shown and pictures.shows_look(pick):
        missing.append(f"{pick_words(pick)}, but no picture of the built result came after that")
    said = follow_up_words(ticket, since or 0.0)
    later, unknown = follow_ups(root, ticket, said) if said else ([], [])
    if said and not later:
        missing.append(f"the helper wrote '{_clip_words(said[0])}' but there is no follow-up ticket")
    elif unknown:
        missing.append(f"the follow-up {unknown[0]} the helper named does not exist")
    if missing:
        res = _back_or_leave("; ".join(missing[:2]), sent_back)
        return {**res, **own} if res["verdict"] == "leave" else res
    if apart:
        return {"verdict": "leave", "why": apart, **own}
    open_later = [t for t in later if t.get("status") not in FINISHED]
    if open_later:
        keys = ", ".join(str(t.get("key") or t["id"]) for t in open_later[:3])
        # no saved verdict: the pass looks again each time, so it turns ready when the follow-up is finished
        return {"verdict": "wait", "why": f"the follow-up {keys} is not finished yet; looked at again later."}
    uncovered = [p for p in proof["uncovered"] if not _covered(p, items)]
    if uncovered:
        return {"verdict": "leave", "why": f"Done when part '{uncovered[0]}' has no task.", **own}
    done = [pick_words(pick)] if pick else []
    if shown:
        done.append(f"{_n('picture', shown)} of the built result after that")
    if pick and (approved := result_approved(ticket, since or 0.0)):
        done.append(approved)
    if prs:
        done.append(f"{'pull request' if len(prs) == 1 else 'pull requests'} {', '.join(prs)} merged green")
    if later:
        done.append("follow-up " + ", ".join(str(t.get("key") or t["id"]) for t in later[:3]) + " finished")
    if items:
        done.append("every step has evidence")
    return {"verdict": "leave", "why": READY + _and(done) + ".", "ready": True, **own}


def _covered(part: str, items: list[dict]) -> bool:
    want, found = part_match(part, items)
    return bool(want) and len(found) * 5 >= len(want) * 2


def _clip_words(text: str, n: int = 120) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"


def _first_sentence(text) -> str:
    t = " ".join(str(text or "").split())
    if not t:
        return ""
    i = t.find(". ")
    t = t[: i + 1] if i > 0 else t
    t = t[:160].rstrip()
    return t if t.endswith((".", "!", "?")) else t + "."


def _back_or_leave(why: str, sent_back: int) -> dict:
    if out_of_rounds(sent_back):
        return {"verdict": "leave", "why": f"{sent_back_text(sent_back)} and still: {why}."}
    return {"verdict": "back", "why": why}


# ORCH-4329: ONE send-back counter for the proof check at the move to Review, this Reviewer, its second look
# and the Auto Reviewer: at most proofcheck.MAX_ROUNDS rounds in all, then the ticket is the person's.


def out_of_rounds(sent_back: int) -> bool:
    from orch import proofcheck

    return int(sent_back or 0) >= proofcheck.MAX_ROUNDS


def sent_back_text(sent_back: int) -> str:
    n = int(sent_back or 0)
    return (
        "sent back once already"
        if n == 1
        else "sent back twice already"
        if n == 2
        else f"sent back {n} times already"
    )


def rounds(root: Path, tid: str) -> int:
    """How often the ticket was sent back so far (every reviewer and the proof check together)."""
    return int(_read_state(root).get(tid, {}).get("back") or 0)


def add_round(root: Path, tid: str) -> int:
    """One more send-back on the shared counter; returns the new count."""
    st = _read_state(root)
    mine = st.get(tid, {})
    mine["back"] = int(mine.get("back") or 0) + 1
    st[tid] = mine
    _write_state(root, st)
    return mine["back"]


# ------------------------------------------------------------------ the pass


# Reviewer mode "propose" (owner, 25 Nov 2026): the verdict is one history line; the card stays on Review.
PROPOSE_LINES = {
    "accept": "The Reviewer proposes to accept: ",
    "back": "The Reviewer proposes to send it back: ",
}
PROPOSAL_WHY_MAX = 300


def _one_line(text) -> str:
    return " ".join(str(text or "").split())[:PROPOSAL_WHY_MAX]


def proposal(hist: list) -> dict | None:
    """{verdict: accept|back, why} when a ticket's newest history line is a Reviewer proposal, else None (the
    ticket moved on after the Reviewer looked, or its newest word was not a proposal)."""
    last = next((h for h in reversed(hist or []) if isinstance(h, dict)), None)
    if not last or last.get("by") != BY or not isinstance(last.get("text"), str):
        return None
    for verdict, head in PROPOSE_LINES.items():
        if last["text"].startswith(head):
            return {"verdict": verdict, "why": _one_line(last["text"][len(head) :])}
    return None


def _state_path(root: Path) -> Path:
    return runs.run_dir(root) / "reviewer.json"


def _read_state(root: Path) -> dict:
    try:
        p = _state_path(root)
        if p.stat().st_size > STATE_MAX:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _write_state(root: Path, state: dict) -> None:
    disk = _read_state(root)  # ORCH-4329: a send-back counted meanwhile (the proof check) is never lost
    for tid, mine in state.items():
        was = int((disk.get(tid) or {}).get("back") or 0)
        if was > int(mine.get("back") or 0):
            mine["back"] = was
    with contextlib.suppress(OSError):
        runs.run_dir(root).mkdir(parents=True, exist_ok=True)
        runs._atomic(_state_path(root), json.dumps(state, indent=1) + "\n")


LEFT_MAX = 300


def remember_left(mine: dict, verdict: str, why: str) -> None:
    """Keep why the Reviewer left a ticket for the person (the Reviewer was not sure), so Needs you can list
    it as stuck (stuck.py, ORCH-426); any other verdict forgets it."""
    if verdict == "leave" and str(why or "").startswith(READY):  # ORCH-3520: checked, nothing unsure
        mine["ready"] = " ".join(str(why).split())[len(READY) :][:LEFT_MAX]
        mine.pop("left", None)
    elif verdict == "leave":
        mine["left"] = " ".join(str(why or "").split())[:LEFT_MAX]
        mine.pop("ready", None)
    else:
        mine.pop("left", None)
        mine.pop("ready", None)


def _send_back(root: Path, tid: str, why: str, if_revision: int | None = None) -> dict:
    note = f"The Reviewer found work missing: {why}. Finish it and send the ticket to Review again."
    t = tickets.ask_for_changes(root, tid, note, BY, if_revision=if_revision)
    from orch import runs_live

    with contextlib.suppress(Exception):  # Busy (no free slot) or a start problem: the ticket waits in line
        runs.start(root, tid, runs_live.AUTOMATION_BY)
    return t


def run(root: Path, dry_run: bool = False, facts_of=None) -> dict:
    """One pass: {"off", "paused", "actions": [{ticket, key, verdict, why, done}]}. dry_run only says it."""
    res = _run(root, dry_run, facts_of)
    if not (dry_run or res["off"] or res["paused"]):
        from orch import ownpasses

        ownpasses.note_ran(root, "reviewer")
    return res


def _run(root: Path, dry_run: bool, facts_of) -> dict:
    from orch import autoreview

    facts_of = facts_of or pr_facts
    answers_on = config.reviewer_answers_on(root)
    plain, auto, away = config.reviewer_on(root), autoreview.active(root), autoreview.away(root)
    if not plain and not answers_on and not auto:
        return {"off": True, "paused": False, "actions": [], "answers": []}
    if brake.paused(root) is not None:
        return {"off": False, "paused": True, "actions": [], "answers": []}
    answers = autoreview.answer_away(root, dry_run) if away else []  # Away first: at once, no wait
    if answers_on:
        answers += answer_routine(root, dry_run)
    if not plain and not auto:
        return {"off": False, "paused": False, "actions": [], "answers": answers}
    from orch import challenger, lookreview

    points = challenger.mode(root) == "on"  # ORCH-4329: its points decide, the second look starts no helper
    now_mode = autoreview.mode(root) + ("+c" if points else "")
    propose = config.reviewer_mode(root) == "propose"
    look = plain and lookreview.on(root) and not propose  # its second look accepts too: never in propose mode
    own = lookreview.own(root) if look else set()
    if look and points and not dry_run:
        lookreview.empty_line(root)
    state = _read_state(root)
    actions = []
    queue = mergequeue.Queue(root)
    in_review = set()
    kinds = config.reviewer_kinds(root)  # a changed list decides every waiting ticket again (ORCH-645)
    for t in tickets.list_all(root):
        if t.get("status") != "review":
            continue
        tid = t["id"]
        in_review.add(tid)
        mine = state.get(tid, {})
        ok_now = bool((review_result(root, t) or {}).get("ok"))
        if (
            mine.get("rev") == t.get("revision")
            and mine.get("kinds", kinds) == kinds
            and mine.get("mode", now_mode) == now_mode
            and not (ok_now and not mine.get("ok"))
        ):
            continue  # nothing changed since (ticket, kinds, switches); an ok since: look again
        if not history.status_here(root, t):
            continue  # ORCH-5310: sync put it in Review: it waits for the person, no line, no helper
        if points and challenger.pending(root, t):
            continue  # its evidence is being checked right now: never accepted before the answer
        if autoreview.held(root, t):  # the owner undid a Reviewer verdict: theirs now, not even a line
            if not dry_run:
                state[tid] = {**mine, "rev": t.get("revision"), "kinds": kinds, "mode": now_mode}
            continue
        drafty = ownerpick.carries_draft(t) or tickets.kind(t) == "draft"  # never accepted: draft_check
        if not drafty and tickets.kids_count(root, tid)["open"]:
            continue  # ORCH-4615: it waits for its sub-tickets; looked at again once they are finished
        itself = (
            closes_itself(root, t, facts_of) if plain else None
        )  # ORCH-1741: no card, whatever kind or size
        facts = [] if itself else [facts_of(u) for u in pr_urls(root, t)]
        back = int(mine.get("back") or 0)
        res = (
            {"verdict": "accept", "why": itself}
            if itself
            else decide(root, t, facts, back, queue)
            if plain
            else None
        )
        if auto and tid not in own and (res is None or (res["verdict"] == "leave" and not res.get("owner"))):
            mine_auto = autoreview.decide(root, t, facts, back)  # None: Human review needed on, or a draft
            if mine_auto is not None:
                res = {**mine_auto, "auto": True}
        if res is None:  # not the Auto Reviewer's and the plain Reviewer is off: untouched, not even a line
            if not dry_run:
                state[tid] = {**mine, "rev": t.get("revision"), "kinds": kinds, "mode": now_mode}
            continue
        if (
            look
            and res["verdict"] == "leave"
            and tid not in own
            and not res.get("owner")
            and not res.get("auto")
        ):  # second look (ORCH-175)
            res = lookreview.triage(t, facts, res, back, root, points) or res
        row = {"ticket": tid, "key": t.get("key") or tid, **res, "done": False}
        if res["verdict"] == "wait" or dry_run:
            actions.append(row)
            continue
        try:
            if (
                propose and res["verdict"] in PROPOSE_LINES
            ):  # nothing closes by itself: one line, the card stays
                after = tickets.log(root, tid, PROPOSE_LINES[res["verdict"]] + _one_line(res["why"]), BY)
                row["proposed"] = True
            elif res.get("auto"):
                after = autoreview.act(root, t, res)
                if res["verdict"] == "back":
                    mine["back"] = back + 1
            elif res["verdict"] == "accept":
                after = tickets.accept_for_owner(root, tid, res["why"], if_revision=t.get("revision"))
            elif res["verdict"] == "back":
                after = _send_back(root, tid, res["why"])
                mine["back"] = int(mine.get("back") or 0) + 1
            elif res["verdict"] == "queue":
                after = lookreview.queue(root, tid, res["why"])
            elif res.get("ready"):
                after = tickets.log(root, tid, "Checked by the Reviewer, " + res["why"], BY)
            else:
                after = tickets.log(root, tid, "Left for you by the Reviewer: " + res["why"], BY)
        except Refused as e:  # changed under us (moved, answered): look again next pass
            row["why"] = str(e)
            actions.append(row)
            continue
        mine["rev"], mine["mode"] = after.get("revision"), now_mode
        if ok_now:
            mine["ok"] = True
        mine["kinds"] = kinds
        remember_left(mine, res["verdict"], res["why"])
        state[tid] = mine
        row["done"] = True
        actions.append(row)
    if not dry_run:
        for tid in list(state):  # keep "sent back once" while the ticket is worked on; forget finished ones
            if tid not in in_review:
                with contextlib.suppress(Refused, OSError, ValueError):
                    if tickets.load(root, tid).get("status") in ("done", "dropped"):
                        state.pop(tid)
                        continue
                state[tid].pop("rev", None)
        _write_state(root, state)
    second = lookreview.tend(root, dry_run) if look and not points else []
    return {"off": False, "paused": False, "actions": actions, "answers": answers, "second_look": second}


VERDICT_WORDS = {
    "accept": "accepted for you",
    "leave": "left for you",
    "back": "sent back",
    "wait": "not yet",
    "queue": "in line for a second look",
}


def text(result: dict, dry_run: bool = False) -> str:
    if result.get("off"):
        return ("The Reviewer is off here. Turn it on: orch config set workflow.reviewer on "
                "(or the Auto Reviewer on the Review page)")  # fmt: skip
    if result.get("paused"):
        return "Automation is paused here: the Reviewer did nothing. Turn it back on: orch resume."
    lines = []
    for a in result["actions"]:
        word = VERDICT_WORDS[a["verdict"]]
        who = f"Auto Reviewer ({a['kind']}): " if a.get("auto") else ""
        lines.append(f"{a['key']}: {who}{'would be ' if dry_run else ''}{word}: {a['why']}")
    lines += [f"Second look: {x}" for x in result.get("second_look") or []]
    for a in result.get("answers") or []:
        if a["routine"]:
            word = "would be answered for you" if dry_run or not a["done"] else "answered for you"
            word += " in Away mode" if a.get("away") else ""
            lines.append(f"{a['key']} {a['question']}: {word}: {a['answer']}")
        elif dry_run:
            lines.append(f"{a['key']} {a['question']}: left for you: {a['why']}")
    return "\n".join(lines) or "Nothing in Review to look at."


# ------------------------------------------------------------------ routine questions (ORCH-176)

ROUTINE_WAIT = 30 * 60  # seconds open before the Reviewer answers (the owner, when awake, sees it first)
# What stays with the owner (owner, ORCH-176: "Not included: concept, words, money, production"), by words in
# the question, its options or the ticket title. A hit only leaves the question for the owner (fails safe).
STAYS = {  # words split by spaces; each one is a regular expression
    "concept": "concepts? commands? settings? features? options? workflows? rules? roles? plans? designs?"
    r" approach(es)? behaviou?rs? should\s(a|the)\s(person|user|owner)",
    "words": "word(s|ing)? texts? names? renamed? labels? titles? messages? copy phrases? terms? nouns?",
    "look": "looks? pictures? screenshots? layouts? pages? screens? colou?rs? visual ui ux 1280 390 1920"
    " mockups? style icons? cards? show(s|n|ing)? boards? columns? buttons? dialogs? tabs? menus? lists?"
    " filters? panels? widths? dashboard phone",
    "money": "costs? prices? pay paid money budget credits? subscriptions? accounts? billing invoices?",
    "production": "production prod deploy(s|ed|ment)? releases? servers? relay publish(ed|ing)? main"
    " customers? public outside users? send email vps",
    "cannot be undone": "delete[sd]? remov(e|es|ed|ing) drop(s|ped)? irreversible undo(ne)? force secrets?"
    " passwords? tokens? keys? security merge[sd]? wipe reset migrat(e|ion)",
}
STAYS_RE = {k: re.compile(rf"(?<![\w-])({'|'.join(v.split())})(?![\w-])", re.I) for k, v in STAYS.items()}
MONEY_MARK = re.compile(r"[$€£]")
ROUTINE_TEXT_MAX = 2000
PLAIN_TEXT = re.compile(r"[\x20-\x7e\n\t]*")  # printable ASCII only
ROUTINE_WHY = (
    "routine: a plain question with the helper's recommendation, no concept, words, look, money or production"
)


def routine(root: Path, ticket: dict, q: dict, now: float | None = None) -> tuple[bool, str]:
    """(True, why) when the Reviewer may answer this question for the owner, else (False, why it stays)."""
    now = time.time() if now is None else now
    if ticket.get("general") is True:
        return False, "a Chat question"
    if q.get("answer") is not None or q.get("taken_back") is not None:
        return False, "already settled"
    if q.get("owner_only"):  # ORCH-425: the owner undid the Reviewer's answer; ORCH-5363: asked so
        return False, "only you answer it"
    if ownerpick.is_draft_card(q):  # ORCH-582
        return False, "a draft for you to pick"
    if q.get("card") is not None or q.get("action") is not None:
        return False, "a card for you to see"
    if q.get("kind") not in (None, "plain"):
        return False, "an add-on's own question"
    opts = q.get("options") or []
    if len(opts) < 2 or q.get("recommended") not in opts:
        return False, "no recommended option"
    asked = _at(q.get("asked_at")) if q.get("asked_at") else None  # older questions: left for the owner
    if asked is None or now - asked < ROUTINE_WAIT:
        return False, "asked less than 30 minutes ago"
    text = " ".join([str(q.get("text") or ""), *map(str, opts), str(ticket.get("title") or "")])
    text = unicodedata.normalize("NFKC", text)
    if not PLAIN_TEXT.fullmatch(text) or len(text) > ROUTINE_TEXT_MAX:  # look-alikes, hidden marks: fail safe
        return False, "not plain short text"
    hits = [k for k, rx in STAYS_RE.items() if rx.search(text) or (k == "money" and MONEY_MARK.search(text))]
    if hits:
        return False, "names " + ", ".join(hits)
    return True, ROUTINE_WHY


QUOTE_STALE = "the person's words it quotes changed since: they answer it themselves"
NOT_ASKED_HERE = "it was not asked like this on this computer"  # ORCH-5310: it came through sync


def quote_stale(root: Path, ticket: dict, q: dict) -> bool:
    """ORCH-2183: a question quoting a person whose words, or the ticket's goal, changed since is never
    answered for them (it asks again instead of only warning)."""
    from orch import cardcontext

    return "said" in q and cardcontext.stale(root, ticket, q) is not None


def answer_routine(root: Path, dry_run: bool = False, now: float | None = None) -> list[dict]:
    """Every open question on a working ticket: answer the routine ones for the owner. Returns
    [{ticket, key, question, routine, why, answer, done}]."""
    out = []
    for t in tickets.list_all(root):
        if t.get("status") in ("done", "dropped"):
            continue
        for q in t.get("questions") or []:
            if q.get("answer") is not None:
                continue
            ok, why = routine(root, t, q, now)
            if ok and quote_stale(root, t, q):
                ok, why = False, QUOTE_STALE
            if ok and not history.shown_here(root, t, q):
                ok, why = False, NOT_ASKED_HERE
            row = {"ticket": t["id"], "key": t.get("key") or t["id"], "question": q["id"], "routine": ok,
                   "why": why, "answer": q.get("recommended") if ok else None, "done": False}  # fmt: skip
            if ok and not dry_run:
                try:
                    tickets.answer_for_owner(root, t["id"], q["id"], tickets.question_digest(q), why)
                    row["done"] = True
                except Refused as e:  # changed under us: look again next pass
                    row["routine"], row["why"], row["answer"] = False, str(e), None
            out.append(row)
    return out


# ------------------------------------------------------------------ what was accepted for the owner


def since_time(word: str | None, now: float | None = None) -> str:
    """today (default) | yesterday | YYYY-MM-DD -> the ISO time it starts (local midnight, as UTC)."""
    now = time.time() if now is None else now
    local = datetime.fromtimestamp(now).astimezone()
    w = (word or "today").strip().lower()
    if w == "today":
        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    elif w == "yesterday":
        start = (local - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", w):
        try:
            start = datetime.strptime(w, "%Y-%m-%d").astimezone()
        except ValueError:
            raise Refused("Give today, yesterday or a date like 2026-11-16.") from None
    else:
        raise Refused("Give today, yesterday or a date like 2026-11-16.")
    return start.isoformat(timespec="seconds")


def _at(iso) -> float | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


_VERDICT_HEAD = re.compile(r"^The (?:Auto )?Reviewer found work missing(?: \([a-z]+ work\))?: ")
_VERDICT_TAIL = "Finish it and send the ticket to Review again."  # the history line is cut at 200 characters
_PICTURES = re.compile(
    r"pictures at 1280, 1920 and 390 px wide: \(no picture (?:says|is) ([\d, ]+) px(?: wide)?\)"
)
_ALL_SHOWN = re.compile(r"(\w+) work, all (\d+) points shown")
_POINT_STATE = {
    "(not done)": "is not done",
    "(no evidence)": "has no evidence",
    "(its check failed)": "failed its check",
    "(files changed since its check)": "changed after its check",
    "(not merged yet)": "is not merged yet",
    "(none on the ticket)": "are missing",
    "(none linked)": "is missing",
}


def plain_verdict(why: str) -> str:
    """One plain sentence for a Reviewer verdict (ORCH-1719). The history keeps the long form with its
    prefixes ("The Reviewer found work missing: work is missing: ..."); the Answered list shows this."""
    text = " ".join(str(why or "").split())
    text = _VERDICT_HEAD.sub("", text)
    cut = text.rfind(". F")
    if cut >= 0 and _VERDICT_TAIL.startswith(text[cut + 2 :]):
        text = text[:cut]
    text = re.sub(r"^work is missing: ", "", text)
    text = _PICTURES.sub(
        lambda m: "pictures at " + _and(re.findall(r"\d+", m.group(1))) + " px are missing", text
    )
    text = _ALL_SHOWN.sub(lambda m: f"all {m.group(2)} points of this {m.group(1)} work are shown", text)
    for raw, said in _POINT_STATE.items():
        text = text.replace(": " + raw, " " + said)
    text = text.strip().rstrip(".;: ")
    return (text[:1].upper() + text[1:] + ".") if text else ""


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


_ANSWERED_RAW = re.compile(r"q\d+ = (?P<ans>.*?)(?: \(routine: [^()]*\))?\s*", re.S)


def _answered_words(raw: str) -> str:
    """The history line 'q3 = Morning (routine: ...)' as plain words: 'answered "Morning"'."""
    m = _ANSWERED_RAW.fullmatch(raw.strip())
    return f'answered "{m.group("ans")}"' if m and m.group("ans") else "answered " + raw


def _changed_since(root: Path, start: float | None, only: str | None = None) -> list[dict]:
    """The tickets with a history line at or after `start` (every ticket when None): a line older than `start`
    is never listed, so a ticket whose newest line is older holds nothing (ORCH-1621: only their files are
    read, not all 10,000). A day of slack covers a time written without its zone. only: that ticket alone."""
    from orch import ticketindex

    if start is None:
        return [t for t in tickets.list_all(root) if only is None or t["id"] == only]

    def keep(row: dict) -> bool:
        if only is not None and row.get("id") != only:
            return False
        if row.get("itself_stays"):  # ORCH-4904: a release that still waits is listed whatever the day
            return True
        newest = _at(row.get("last_at")) if row.get("last_at") else None
        return newest is not None and newest >= start - 86400

    return ticketindex.load_where(root, keep)


def accepted(root: Path, since: str, only: str | None = None) -> list[dict]:
    """What the Reviewer, the Auto Reviewer and Away mode did for the owner since `since` (ISO), newest first:
    {ticket, key, title, at, why, sent_back, auto, undo, undone} plus `answer` + `question` for an answer and
    `back` for a send-back (sent_back: the owner sent an accepted ticket back since; undo: what Undo would
    take
    back now, None when it cannot any more; undone: the owner undid it). only: that ticket alone."""
    from orch import autoreview

    start = _at(since)
    out = []
    acc_lines = (tickets.ACCEPTED_LINE, autoreview.AUTO_ACCEPTED_LINE)
    ans_lines = (tickets.ANSWERED_LINE, autoreview.AUTO_ANSWERED_LINE)
    back_lines = (tickets.SENT_BACK_LINE, autoreview.AUTO_SENT_BACK_LINE)
    for t in _changed_since(root, start, only):
        lines = [h for h in history.lines(root, t) if isinstance(h, dict)]
        undone = [
            str(h.get("text") or "")
            for h in lines
            if str(h.get("text") or "").startswith(autoreview.UNDONE_LINE)
        ]
        newest = {}
        for h in lines:
            txt = str(h.get("text") or "")
            if h.get("by") == BY and txt.startswith((*acc_lines, *back_lines)):
                newest["ticket"] = h
        base = {"ticket": t["id"], "key": t.get("key") or t["id"], "title": t.get("title") or ""}
        for h in lines:
            if h.get("by") != BY:
                continue
            txt = str(h.get("text") or "")
            at = _at(h.get("at"))
            if at is None or (start is not None and at < start):
                continue
            prefix = next((p for p in (*acc_lines, *ans_lines, *back_lines) if txt.startswith(p)), None)
            if prefix is None:
                continue
            auto = prefix in (
                autoreview.AUTO_ACCEPTED_LINE,
                autoreview.AUTO_ANSWERED_LINE,
                autoreview.AUTO_SENT_BACK_LINE,
            )
            row = {**base, "at": h.get("at"), "auto": auto, "sent_back": False, "undo": None, "undone": False}
            if prefix in ans_lines:
                qid = txt[len(prefix) :].split(" ", 1)[0]
                shown = history.shown_ticket(root, t)  # person fields only as shown here (history.md)
                q = next((x for x in shown.get("questions") or [] if x.get("id") == qid), None)
                row.update(answer=True, question=qid, why=_answered_words(txt[len(prefix) :]))
                row["undone"] = any(f" on {qid} (" in u for u in undone) and not (
                    q and q.get("answered_by") == BY
                )
                if (
                    q is not None
                    and q.get("answered_by") == BY
                    and q.get("answer") is not None
                    and not q.get("taken_back")
                ):
                    row["undo"] = "answer"
            elif prefix in acc_lines:
                row["why"] = plain_verdict(txt[len(prefix) :])
                now_done = tickets.accepted_by_reviewer(root, t)
                row["sent_back"] = not now_done
                last = newest.get("ticket") is h
                if last and now_done:
                    row["undo"] = "accept"
                row["undone"] = last and not now_done and any("accept" in u for u in undone)
            else:
                row.update(back=True, why=plain_verdict(txt[len(prefix) :]))
                last = newest.get("ticket") is h
                if last and t.get("status") in ("ready", "open") and not runs.snapshot(root, t["id"]).held:
                    row["undo"] = "back"
                row["undone"] = last and t.get("status") == "review" and any("send-back" in u for u in undone)
            out.append(row)
        if any(isinstance(q, dict) and isinstance(q.get("itself"), dict) for q in t.get("questions") or []):
            out += _itself_rows(root, base, t, start)
    out.sort(key=lambda r: str(r["at"]), reverse=True)
    seen = set()
    for r in out:  # ORCH-1719: only the newest accept or send-back of a ticket counts; older ones say so
        if r.get("answer") or r.get("itself"):
            continue
        if r["ticket"] in seen:
            r.update(earlier=True, sent_back=False, undo=None)
        seen.add(r["ticket"])
    return out


def _itself_rows(root: Path, base: dict, t: dict, start: float | None) -> list[dict]:
    """ORCH-4904: what orch did by itself instead of asking (tickets.did_itself), one row each: `why` the
    line, `facts` its details, `undo_label` the way back while it works, `chosen` once the person took it,
    `over` why it no longer can be taken. From `start` on, and any older one that still holds (stays)."""
    out, shown = [], history.shown_ticket(root, t)
    for q in shown.get("questions") or []:
        if (
            not isinstance(q, dict)
            or not isinstance(q.get("itself"), dict)
            or len(q.get("options") or []) != 2
        ):
            continue
        open_, at = tickets.itself_open(q), _at(q.get("asked_at"))
        if at is None or (start is not None and at < start and not (open_ and q["itself"].get("stays"))):
            continue
        chosen = q["answer"] if str(q.get("answered_by") or "").startswith("human:") else None
        out.append({**base, "at": q["asked_at"], "itself": True, "question": q["id"], "why": q["text"],
                    "facts": list(q.get("facts") or []), "auto": False, "sent_back": False,
                    "undo": "itself" if open_ else None, "undo_label": q["options"][1] if open_ else None,
                    "undone": chosen is not None, "chosen": chosen,
                    "over": None if open_ or chosen else q["itself"].get("why")})  # fmt: skip
    return out


def picks_text(picks: list[dict]) -> list[str]:
    """The morning list's own part for drafts (ORCH-582): what waits for the owner's pick, never mixed with
    what the Reviewer did."""
    if not picks:
        return []
    out = [f"Waiting for your pick: {_n('draft', len(picks))}"]
    out += [f"- {r['key']} {r['title']}: {r['card']}" for r in picks]
    return out


def waiting_questions(root: Path) -> list[dict]:
    """Open questions that wait for the person on tickets that are not finished, one row per ticket (draft
    cards are left out: they are in "Waiting for your pick"). A parked ticket (parked.py: in Backlog, or it
    waits on a time, a ticket or the outside) asks nothing now and gives no row, as the Needs you number
    (counts.needs_you) leaves it out (ORCH-5633)."""
    from orch import parked, ticketindex

    out = []
    asleep = parked.ids(root)
    with_open = ticketindex.load_where(
        root, lambda r: bool(r.get("questions_open")) and r.get("status") not in ("done", "dropped")
    )
    for t in with_open:
        if t.get("status") in ("done", "dropped") or t.get("general") is True or t["id"] in asleep:
            continue
        drafts = {q.get("id") for q in ownerpick.waiting_pick(t)}
        qs = [
            q
            for q in t.get("questions") or []
            if q.get("answer") is None and q.get("taken_back") is None and q.get("id") not in drafts
        ]
        if qs:
            text = " ".join(str(qs[0].get("text") or "").split())
            short = text[:160] + ("…" if len(text) > 160 else "")
            key = t.get("key") or t["id"]
            out.append({"ticket": t["id"], "key": key, "title": t.get("title") or "", "questions": len(qs),
                        "text": short})  # fmt: skip
    out.sort(key=lambda r: str(r["key"]))
    return out


# the outcome groups of the digest (ORCH-2539): the first pattern that matches a row's plain verdict wins
_OUTCOMES = (
    ("merged", re.compile(r"\bpull requests? .*\bmerged\b", re.I)),
    ("security review found nothing", re.compile(r"\bsecurity review\b.*\bfound nothing\b", re.I)),
    ("second look found nothing", re.compile(r"\bsecond look found nothing\b", re.I)),
)


def outcome(row: dict) -> str:
    """The group one digest row belongs to, in plain words."""
    if row.get("itself"):
        return "done by orch itself"
    if row.get("answer"):
        return "questions answered for you" + (" (Away mode)" if row.get("auto") else "")
    if row.get("back"):
        return "sent back to the helper"
    why = str(row.get("why") or "")
    return next((name for name, rx in _OUTCOMES if rx.search(why)), "other accepted")


def digest(
    rows: list[dict], word: str = "today", picks: list[dict] | None = None, waiting: list[dict] | None = None
) -> tuple[str, str]:
    """The morning digest, built by orch from the tickets (ORCH-2539, message-standard.md 4.2): a summary
    that leads with the count that needs the person ("2 need you; 35 done for you"), and details that list
    what needs them, then the rest grouped by outcome with a count, then every ticket. The summary passes
    the summary rule (msgsummary) by construction."""
    picks, waiting = picks or [], waiting or []
    live = [r for r in rows if not r.get("earlier") and not r.get("undone") and not r.get("sent_back")]
    need = len(picks) + len(waiting)
    done = len(live)
    head = f"{need} need{'s' if need == 1 else ''} you" if need else "Nothing needs you"
    summary = f"{head}; {_n('thing', done)} done for you {word}." if done else f"{head} {word}."
    details: list[str] = []
    if need:
        details.append("Needs you:")
        details += [f"- {r['key']} {r['title']}: waiting for your pick: {r['card']}" for r in picks]
        details += [
            f"- {r['key']} {r['title']}: "
            + (f"{r['questions']} questions wait" if r["questions"] > 1 else "a question waits")
            + " for you"
            + (f": {r['text']}" if r.get("text") else "")
            for r in waiting
        ]
    if live:
        groups: dict[str, int] = {}
        for r in live:
            groups[outcome(r)] = groups.get(outcome(r), 0) + 1
        details.append(f"Done for you {word}:")
        details += [f"- {name}: {n}" for name, n in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))]
    if rows:
        details.append("Every ticket:")
        details += [
            f"- {r['key']} {r['title']}: {r['why']}"
            + (" (earlier)" if r.get("earlier") else "")
            + (" (you undid it)" if r.get("undone") else " (you sent it back)" if r.get("sent_back") else "")
            for r in rows
        ]
    if any(r.get("undo") for r in rows):
        details.append("Undo one: orch review undo <ticket> (an answer: orch review undo <ticket> <q>)")
    return summary, "\n".join(details)


def accepted_text(rows: list[dict], word: str = "today", picks: list[dict] | None = None) -> str:
    tail = picks_text(picks or [])
    if not rows:
        return "\n".join([f"Nothing was accepted for you {word}.", *tail])
    acc = [r for r in rows if not r.get("answer") and not r.get("back") and not r.get("itself")]
    own = [r for r in rows if r.get("itself")]
    ans = [r for r in rows if r.get("answer")]
    back = [r for r in rows if r.get("back")]
    out = []
    if acc:
        out.append(f"Accepted for you {word}: {_n('ticket', len(acc))}")
        out += [
            f"- {r['key']} {r['title']}: {r['why']}"
            + (" (earlier)" if r.get("earlier") else "")
            + (" (you undid it)" if r.get("undone") else " (you sent it back)" if r["sent_back"] else "")
            for r in acc
        ]
    if ans:
        out.append(f"Answered for you {word}: {_n('question', len(ans))}")
        out += [f"- {r['key']} {r['title']}: {r['why']}" + (" (Away mode)" if r.get("auto") else "")
                + (" (you undid it)" if r.get("undone") else "") for r in ans]  # fmt: skip
    if back:
        out.append(f"Sent back to the helper {word}: {_n('ticket', len(back))}")
        out += [f"- {r['key']} {r['title']}: {r['why']}" + (" (earlier)" if r.get("earlier") else "")
                + (" (you undid it)" if r.get("undone") else "") for r in back]  # fmt: skip
    if own:
        out.append(f"Done by orch itself {word}: {_n('thing', len(own))}")
        out += [f"- {r['key']} {r['question']}: {r['why']}"
                + (f" ({r['undo_label']}: orch review undo {r['key']} {r['question']})"
                   if r.get("undo") else "")
                + (f" (you chose: {r['chosen']})" if r.get("chosen") else "") for r in own]  # fmt: skip
    if any(r.get("undo") and not r.get("itself") for r in rows):
        out.append("Undo one: orch review undo <ticket> (an answer: orch review undo <ticket> <question>)")
    return "\n".join(out + tail)
