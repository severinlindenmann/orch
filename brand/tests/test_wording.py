"""Fail when a "never use" word (docs/wording.md) is added to a UI string file or to text in orch's Python code.

Python files (the CLI and the add-ons print what they hold) count every string literal except docstrings and
lowercase keys, flags and patterns kept for data compatibility (`"proof"`, `"--proof-target"`, `"a|b|proof"`).
"proof", "agent", "approval" and "stuck" are also caught in lowercase ("No proof yet"), and "phone link" (Relay) in any
case, also as a whole string of its own (ORCH-4857). "nudge" (the word is Remind) is caught in any case and form
("A nudge", "nudging"), also in the Documentation page's files (ORCH-5620).

Today's hits are listed in wording_allowlist.json (file -> word -> count), so the test is green now and every new hit fails.
`python brand/tests/test_wording.py` prints the todo list (all current hits) for the lanes that own those files.
"""

import ast
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = Path(__file__).with_name("wording_allowlist.json")

NEVER = [
    "Request", "Requests", "Job", "Issue", "Todo", "Subtask", "Over to you", "Approval",
    "Sign-off", "Recommended", "Proof", "Artifact", "Scheduler", "Cron", "Schedule", "Bot", "NetBird",
    "Peer", "Node", "Sign", "Signed", "Signature", "signed", "signature", "Agent", "Agents", "Projects",
    "Stuck", "On hold",
]  # fmt: skip
# "Inbox" is the drop place's word since the owner approved draft M (ORCH-3997 q7, ORCH-4001); "Needs you" stays
# the word for what waits for the person.
# "Issue" alone is banned; an outside item keeps its tool's own word ("GitHub issue", "Jira Issue"): see wording.md
TOOLS = ("GitHub", "GitLab", "Jira", "Linear", "Trello")
_ISSUE = "".join(f"(?<!{t} )" for t in TOOLS) + "Issue"
# the page login keeps its words ("Sign in", "signed out"): only confirming a choice must not use them
_LOGIN = r"(?![ -]?(?:in|out|up|on)(?![A-Za-z]))"
_SPECIAL = {"Issue": _ISSUE, "Sign": "Sign" + _LOGIN, "Signed": "Signed" + _LOGIN, "signed": "signed" + _LOGIN}
WORD = re.compile(
    r"(?<![A-Za-z])("
    + "|".join(sorted((_SPECIAL.get(w, re.escape(w)) for w in NEVER), key=len, reverse=True))
    + r")(?![A-Za-z])"
)
# lowercase never-words that are only ever the screen word in a sentence; a key-like neighbour (proof-chip,
# task_proof, proof.js) is code, not text
LOWER = re.compile(r"(?<![A-Za-z_.=-])(proofs?|agents?|approvals?|stuck)(?![A-Za-z_:-]|\.\w)")
# the relay add-on is Relay on screen (ORCH-2166); two words, so any case is text and never a key
PHONE_LINK = re.compile(r"(?<![A-Za-z-])phone links?(?![A-Za-z])", re.IGNORECASE)
# asking a helper to go on is Remind (ORCH-2521): "nudge" in any case and form is text ("A nudge"), unless a
# key-like neighbour makes it code (nudge-btn, nudged_at, swipe-nudge)
NUDGE = re.compile(r"(?<![A-Za-z_.=-])nudg(?:e[sd]?|ing)(?![A-Za-z_:-]|\.\w)", re.IGNORECASE)
# a string with no space made of lowercase key characters is a data key, flag, class or pattern, not text
KEYLIKE = re.compile(r"[a-z0-9_.:/|\\-]*")

# Where a subscription stops is a "stop" (owner, ORCH-4914; docs/wording.md). The old names of the same thing, in the
# files that show it; a money limit of an API credit keeps its word, so "limit" alone is fine.
STOP_NEVER = re.compile(
    r"(?i)switche[sd] (?:early )?at \d|switches (?:early )?at '|at its stop'|its own (?:\S+ )?limit\b"
    r"|every (?:account|subscription) is at (?:or near )?(?:its|a) limit|usage's limits win"
)
STOP_FILES = [
    "workspace-addons/usage/src/orch_usage/web/usage.js",
    "workspace-addons/usage/src/orch_usage/web/index.html",
    "workspace-addons/dashboard/src/orch_dashboard/web/pages/settings.js",
    "workspace-addons/dashboard/src/orch_dashboard/web/pages/settings-limits.js",
]

UI_GLOBS = [
    "workspace-addons/*/src/**/web/*.js",
    "workspace-addons/*/src/**/web/pages/*.js",
    "workspace-addons/*/src/**/web/*.html",
    "workspace/src/orch_ui/static/*.js",
    "workspace/src/orch_ui/static/*.html",
    "workspace/src/orch_ui/static/*.css",
    # the Documentation page's text (ORCH-5620): orch's own pages, each add-on's pages, the gallery's copy
    "workspace/src/orch/docs.json",
    "workspace-addons/*/src/**/docs.json",
    "workspace/src/orch_ui/static/samples/*.js",
    "mobile/OrchMobile/Views/*.swift",
    "relay/web/*.html",
    "publish/web/*.html",
    "publish/web/portal.js",
    "publish/web/file.js",
    "publish/web/frame.js",
]
PY_GLOBS = ["workspace/src/**/*.py", "workspace-addons/*/src/**/*.py"]
# "quoted string" or >tag text<. Comments and identifiers are not UI text.
STRING = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`|>([^<>]+)<")
# code that is not shown: skip files that only hold kit internals
SKIP_FILES = {
    "workspace/src/orch_ui/static/tokens.css",
    "workspace/src/orch_ui/static/icons.js",
    "workspace/src/orch_ui/static/novnc.js",  # noVNC as it is, a library: it shows no words
}


def ui_files():
    seen = set()
    for g in UI_GLOBS:
        for p in sorted(ROOT.glob(g)):
            rel = p.relative_to(ROOT).as_posix()
            if p.is_file() and rel not in SKIP_FILES and rel not in seen:
                seen.add(rel)
                yield rel, p


MANIFEST_GLOBS = ["workspace-addons/*/src/**/orch-addon.toml", "workspace/src/orch/shipped_addons.json"]
MANIFEST_TEXT = re.compile(r'(?m)^\s*"?(?:description|label|title|subtitle)"?\s*[=:]\s*"((?:[^"\\\n]|\\.)*)"')


def manifest_files():
    for g in MANIFEST_GLOBS:
        for p in sorted(ROOT.glob(g)):
            if p.is_file():
                yield p.relative_to(ROOT).as_posix(), p


def manifest_words() -> list[str]:
    """Never-words in the shown text of every add-on manifest (description, label, title, subtitle)."""
    out = []
    for rel, p in manifest_files():
        for m in MANIFEST_TEXT.finditer(p.read_text(errors="ignore")):
            out += [f"{rel}: '{w}' in \"{m.group(1)[:60]}\"" for w in never_words(m.group(1))]
    return out


def py_files():
    seen = set()
    for g in PY_GLOBS:
        for p in sorted(ROOT.glob(g)):
            rel = p.relative_to(ROOT).as_posix()
            if p.is_file() and rel not in seen:
                seen.add(rel)
                yield rel, p


def never_words(text: str) -> list[str]:
    """The never-words in one piece of shown text (a string's content, quotes allowed around it)."""
    if KEYLIKE.fullmatch(text.strip("\"'`")):
        return []
    found = WORD.findall(text) + LOWER.findall(text) + [w.lower() for w in PHONE_LINK.findall(text)]
    return found + ["nudge"] * len(NUDGE.findall(text))


def py_strings(source: str) -> list[str]:
    """Every string literal of a Python file (f-string parts too), docstrings left out."""
    tree = ast.parse(source)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    return [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
    ]


def stop_words() -> list[str]:
    """Old names of a subscription's stop in the files that show it (comments and docstrings left out)."""
    out = []
    for rel in STOP_FILES:
        for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
            code = line.split("  // ")[0]
            if not code.lstrip().startswith(("//", "/*", "*", "<!--")):
                out += [f"{rel}: {m}" for m in STOP_NEVER.findall(code)]
    for p in sorted((ROOT / "workspace-addons/usage/src/orch_usage").glob("*.py")):
        for s in py_strings(p.read_text(encoding="utf-8")):
            out += [f"{p.name}: {m}" for m in STOP_NEVER.findall(s)]
    return out


def test_where_a_subscription_stops_has_one_word():
    assert stop_words() == []
    table = (ROOT / "docs" / "wording.md").read_text(encoding="utf-8")
    assert re.search(r"\| the percent of a subscription[^|]*\| Stop [^|]*\| `orch usage limit", table)


def hits() -> dict[str, Counter]:
    out: dict[str, Counter] = {}
    for rel, p in ui_files():
        c: Counter = Counter()
        for line in p.read_text(errors="ignore").splitlines():
            if line.lstrip().startswith(("//", "/*", "*", "<!--")):
                continue
            for m in STRING.finditer(line):
                c.update(never_words(m.group(1) if m.group(1) is not None else m.group(0)))
        if c:
            out[rel] = c
    for rel, p in py_files():
        c = Counter(w for text in py_strings(p.read_text(errors="ignore")) for w in never_words(text))
        if c:
            out[rel] = c
    return out


def test_no_new_never_words():
    allowed = json.loads(ALLOWLIST.read_text())
    new = []
    for rel, c in hits().items():
        for w, n in c.items():
            if n > allowed.get(rel, {}).get(w, 0):
                new.append(f"{rel}: '{w}' x{n} (allowed {allowed.get(rel, {}).get(w, 0)})")
    assert not new, "words from docs/wording.md 'never use':\n" + "\n".join(new)


def test_wording_table_lists_every_never_word():
    table = (ROOT / "docs" / "wording.md").read_text()
    for w in NEVER:
        assert w.replace("Requests", "Request") in table, f"{w} missing from docs/wording.md"


def test_allowlist_has_no_stale_entries():
    allowed = json.loads(ALLOWLIST.read_text())
    now = hits()
    stale = [f"{rel}: {w}" for rel, ws in allowed.items() for w, n in ws.items() if now.get(rel, {}).get(w, 0) < n]
    assert not stale, "lower these in wording_allowlist.json (good news, words were removed):\n" + "\n".join(stale)


def todo() -> str:
    lines = [f"{rel}: " + ", ".join(f"{w} x{n}" for w, n in sorted(c.items())) for rel, c in hits().items()]
    return "\n".join(lines) or "(none)"


# ORCH-5420: docs/wording.md says Replace (never Rotate), Try again (never Retry) and Confirm (never Approve).
# Quoted text only: a string of lowercase key characters (a test id, an address, an activity kind) is not on screen.
OLD_ACTION = re.compile(r"\bRotat(?:e|ed|ing)\b|\b[Rr]etry(?:ing)?\b|\bApprove publishing\b|\byour approval\b")
QUOTED = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"")


def old_action_words(text: str) -> list[str]:
    strings = (m.group()[1:-1] for m in QUOTED.finditer(text))
    # a test id with a value in it ("sorted-retry-\\(id)") is a key too
    return [s for s in strings if not KEYLIKE.fullmatch(re.sub(r"\\\([^)]*\)", "", s)) and OLD_ACTION.search(s)]


def test_relay_feeds_and_phone_say_replace_try_again_and_confirm():
    assert old_action_words("button('Rotate link') toast('Retry requested') Button(\"Retry\")") == ["Rotate link", "Retry requested", "Retry"]
    assert old_action_words("'/push/retry' 'rotated' \"receipt-retry\" 'Try again'") == []
    portal = (ROOT / "relay/web/portal.html").read_text(encoding="utf-8")
    # the page about signatures themselves keeps its words
    feeds = portal[portal.index("// ---------- subscribers ----------") :]
    found = {"relay/web/portal.html": old_action_words(feeds)}
    for p in sorted((ROOT / "mobile/OrchMobile").rglob("*.swift")):
        code = "\n".join(line for line in p.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("//"))
        found[p.relative_to(ROOT).as_posix()] = old_action_words(code)
    assert {f: w for f, w in found.items() if w} == {}


if __name__ == "__main__":
    if "--write-allowlist" in sys.argv:
        ALLOWLIST.write_text(json.dumps({r: dict(c) for r, c in hits().items()}, indent=1, sort_keys=True) + "\n")
    print(todo())


def test_issue_is_allowed_only_with_a_tool_name_in_front():
    assert WORD.findall('"GitHub Issue" "Jira Issue 4"') == []
    assert WORD.findall('"Issue" "New Issue"') == ["Issue", "Issue"]


def test_python_text_is_checked_but_keys_and_docstrings_are_not():
    src = '"""Proof files: the docstring is not shown."""\nKEY = "proof"\nFLAG = "--proof-target"\n'
    src += 'def f(n):\n    """No proof here either."""\n    return f"Proof: {n}" + "A proof file is too big."\n'
    assert sorted(w for t in py_strings(src) for w in never_words(t)) == ["Proof", "proof"]


def test_lowercase_proof_only_as_a_word():
    assert never_words("No proof yet") == ["proof"] and never_words("done only with proof.") == ["proof"]
    assert never_words("chip proof-chip") == [] and never_words("task_proof") == [] and never_words("proof.js") == []


def test_confirm_words_replace_the_old_ones():
    assert WORD.findall('"Sign" "Signed. Saved." "Needs your signature" "You have signed this"') == ["Sign", "Signed", "signature", "signed"]
    assert WORD.findall('"Sign in" "Signed out" "signed in as Mia" "Sign-in" "Confirm" "Needs your OK" "design" "assigned"') == []


def test_agent_is_a_never_word_the_screen_word_is_helper():
    assert never_words("Starts agent runs") == ["agent"] and never_words("Your Agent proposes") == ["Agent"]
    assert never_words("Starts helper runs") == [] and never_words("agent:claude") == []


def test_phone_link_approval_and_stuck_are_caught_in_sentences():
    """ORCH-4857: the screen words are Relay, your OK and Blocked."""
    assert never_words("Live on phone link") == ["phone link"] == never_words("'phone link'") == never_words("Phone link")
    assert never_words("Waiting for approval") == ["approval"] and never_words("' approval'") == ["approval"]
    assert never_words("ORCH-12 is stuck. ") == ["stuck"]
    assert never_words("Live on Relay, waiting for your OK, ORCH-12 is blocked. your own-phone links") == []
    # keys, addresses and states kept for the files are code, not text
    assert never_words("waiting_approval") == never_words("stuck") == never_words("#tickets?view=stuck") == []


def test_nudge_is_caught_in_any_case_and_in_the_documentation_pages():
    """ORCH-5620: the Documentation page still said "A nudge" after the action became Remind."""
    assert never_words("A nudge") == never_words("Nudge") == never_words("NUDGE the helper") == ["nudge"]
    assert never_words("starting, nudging or stopping helpers") == ["nudge"] == never_words("Nudged 2 helpers")
    # keys, classes and state names are code, not text
    assert never_words("nudge") == never_words("swipe-card nudge-on") == never_words("sets nudged_at") == []
    assert never_words("A reminder") == [] and "nudge" in docs_table_never("ask a stopped or idle helper to go on")
    checked = {rel for rel, _ in ui_files()}
    assert {"workspace/src/orch/docs.json", "workspace/src/orch_ui/static/samples/docs-sample.js"} <= checked
    assert any(rel.startswith("workspace-addons/") and rel.endswith("/docs.json") for rel in checked)


# The plain words of the last column of docs/wording.md: e2e/dash_page_health.cjs bans each one on every dashboard page,
# also when its row is about the phone (ORCH-6151). Listed here so that shows in the light set, not in a queue group.
PAGE_WIDE = """
a warning box, about N min, Accept all, Add reference, Agent, Approval, Approve, Approved, Artifact,
At its stop, Batch, Bot, Budget cap, Budget for this workspace, Bulk close, Bundle, Cancelled, Check result, CLI, Connector, Contacts, Cookies,
Credential, Cron, Deleted, Disable, Dismiss, Draft, Drop box, Ends in, Expired, Expires, Follow, Helper access,
Helpers at once, Hidden, Human, Human review needed, Idle, Ignore, Inbox for Needs you, Integration, Issue, Job, Kill switch,
Launcher, Lease, Limit, Log in again, Logged out, Login ended, Logins and keys, Maybe, Memory, Muted, Mutex,
Needs renewing, Node, Not answering, Nudge, Offline, On hold, Open a terminal, Open the session, Peer, Pending,
Phone link, Ping, Plugin, Poke, Prepare new tickets right away, Prepare tickets when I save,
Profile, Projects, Proof, Proposal, Quiet, Re-authenticate, Recommended,
Reference, References, Regarding, Reject, Remember me, Remind me, Renew key, Request, Result to check, Retry,
Rotate, Safe key entry, Schedule, Scheduler, Semaphore, Session, Shared, Shared pages, Sign, Sign-off,
Signature, signed, Signed, Skip, Skipped, Snoozed, Start waiting tickets by budget,
Stop, Stop all, Stopped working, Stuck, Subject, Subscribe,
Subtask, Switches at, Target, Tip, Todo, Token, Unknown, Vault, Withdrawn, Working well,
"""


def page_wide_words(table: str) -> set[str]:
    """The same reading as neverList() in e2e/dash_page_health.cjs."""
    out: set[str] = set()
    for line in table.splitlines():
        cells = [c.strip() for c in line.split("|")]
        if len(cells) < 6 or not cells[1] or re.fullmatch("-+", cells[1]) or cells[1] == "Thing":
            continue
        for w in (x.strip() for x in cells[-2].split(",")):
            if w and w != "-" and not re.search(r"""[()"'<>`]""", w):
                out.add(w)
    return out


def test_a_new_page_wide_word_is_said_out_loud():
    now = page_wide_words((ROOT / "docs" / "wording.md").read_text(encoding="utf-8"))
    listed = {w.strip() for w in PAGE_WIDE.replace("\n", ",").split(",") if w.strip()}
    assert not now - listed, (
        f"docs/wording.md: {sorted(now - listed)} is now banned on EVERY dashboard page (e2e/dash_page_health.cjs). "
        "To ban it in one place only, add a note in brackets; else add it to PAGE_WIDE here and check the pages."
    )
    assert not listed - now, f"take {sorted(listed - now)} out of PAGE_WIDE: docs/wording.md no longer bans it"


def docs_table_never(what: str) -> str:
    """The lowercase "never" cell of the docs/wording.md row that starts with these words."""
    for line in (ROOT / "docs" / "wording.md").read_text(encoding="utf-8").splitlines():
        if line.startswith(f"| {what}"):
            return line.rstrip(" |").rsplit("|", 1)[-1].lower()
    return ""


def test_addon_texts_are_word_checked():
    files = [rel for rel, _ in manifest_files()]
    assert any(f.endswith("orch-addon.toml") for f in files) and "workspace/src/orch/shipped_addons.json" in files
    assert not manifest_words(), "words from docs/wording.md 'never use' in add-on texts:\n" + "\n".join(manifest_words())
    for rel, p in manifest_files():  # also "remote" (the Sync page says another computer or your own storage)
        for m in MANIFEST_TEXT.finditer(p.read_text(errors="ignore")):
            assert not re.search(r"\bremote\b", m.group(1), re.I), f"{rel}: 'remote' in add-on text"


def test_ready_status_is_to_do_in_the_cli_and_the_table():
    """ORCH-3407: one word for one thing: the dashboard and the CLI both say To do for `ready`."""
    # brand tests run without the orch package installed: read the word from the source
    source = (ROOT / "workspace" / "src" / "orch" / "tickets.py").read_text(encoding="utf-8")
    assert '"ready": "To do",' in source and '"ready": "Ready"' not in source
    table = (ROOT / "docs" / "wording.md").read_text(encoding="utf-8")
    assert re.search(r"\| status of a ticket[^|]*\| To do [^|]*\| `ready`", table)


# Old names in the CLI's sentences that the word list above cannot ban alone ("Ready to merge" is fine).
OLD_CLI = re.compile(
    r"\b(?:in|to|from) Ready\b|\bReady tickets\b|\b(?:when|filling) Ready\b"
    r"|\b(?:[Oo]nly a|[Aa]sk the) human\b"
    r"|\b(?:[Aa]dded|[Rr]emoved|[Cc]hanged|no|web|a|invalid) references?\b"
    r"|\brecommended answer\b(?! answered_by)"  # answered_by: a list of field names
)
OLD_HISTORY = {"Moved to Ready by the dispatcher:"}  # read, never written: lines saved before 24 Dec 2026


def old_cli_words(source: str) -> list[str]:
    return [m for s in py_strings(source) if s not in OLD_HISTORY for m in OLD_CLI.findall(s)]


def test_the_cli_says_to_do_link_person_and_suggested():
    found = [
        f"{p.relative_to(ROOT).as_posix()}: {m}"
        for p in sorted((ROOT / "workspace" / "src" / "orch").rglob("*.py"))
        for m in old_cli_words(p.read_text(encoding="utf-8"))
    ]
    assert not found, "say To do, link, person, suggested (docs/wording.md):\n" + "\n".join(found)
    assert sorted(old_cli_words('x = f"{n} in Ready"; y = "Ask the human to run it"')) == ["Ask the human", "in Ready"]
    assert old_cli_words('x = "Ready to merge"; y = "Added link https://a.b"') == []
