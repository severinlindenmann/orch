"""ONE rule decides how a ticket's person fields show (orch.history, contracts/history.md). Readers never read
a ticket's `history`, an evidence entry's `by`, or test a value for "human:" themselves: they take
history.lines / shown_ticket / shown_json / is_person_line. This lint keeps it that way. The allowlist names
the WRITERS (the append points, merge and sync code that must see the stored bytes) and readers that read no
author, each with its reason; a new entry needs the same."""

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OWNER = "workspace/src/orch/history.py"

# (file, innermost function) -> why it may read the raw field
ALLOW = {
    # writers: core's append points and the one write path
    ("workspace/src/orch/tickets.py", "add_history"): "THE history-append point",
    ("workspace/src/orch/chat.py", "copy_history"): "writer: sets the time of the line add_history just made",
    ("workspace/src/orch/people.py", "stamp"): "writer: names the person on a line core just made",
    # readers that read no author
    ("workspace/src/orch/tickets_files.py", "attach"): "writer: is the line already there (its text only)",
    ("workspace/src/orch/tickets_files.py", "note_results"): "writer: files with a line already (text only)",
    ("workspace/src/orch/tickets_status.py", "quiet_since"): "timestamps only (Quiet since, G2)",
    ("workspace/src/orch/ticketindex.py", "_row"): "timestamps only (newest line time for Quiet since)",
    ("workspace/src/orch/standing.py", "quiet_week"): "timestamps only (Quiet for a week, ORCH-4985)",
    ("workspace/src/orch/ticketindex.py", "event_at"): "timestamps only (work-check, ORCH-4802)",
    ("workspace/src/orch/ticketindex.py", "done_at"): "time and text of the done line, no author (ORCH-3569)",
    ("workspace/src/orch/ticketindex.py", "_chat_count"): (
        "chat line count picks which tickets ticketchats reads; it counts the shown lines (ORCH-1621)"
    ),
    ("workspace/src/orch/phone_view.py", "phone_proof"): "evidence files for the phone, no author",
    ("workspace/src/orch/tickets_steps.py", "trim_runs"): "writer: caps recorded runs",
    ("workspace/src/orch/spacelead.py", "_own_lines"): "writer: is this report there (report ids only)",
    # add-ons that read tickets from orch's CLI JSON (already shown by cli._out -> history.shown_json)
    ("workspace-addons/automation/src/orch_automation/loop.py", "others"): "CLI JSON (shown); counts lines",
    (
        "workspace-addons/factory/src/orch_factory/authority.py",
        "history",
    ): "CLI JSON (shown); Factory's one reader of history",
    ("workspace-addons/automation/src/orch_automation/needs.py", "rows"): "CLI JSON (shown); orchcli.person",
    ("workspace-addons/automation/src/orch_automation/fixcheck.py", "fix_now"): (
        "CLI JSON (shown): Fix now only for answered_by human:; unproven shows as synced (ORCH-4566)"
    ),
    # the dashboard: data.shown is the one entry (core rule, fail closed without the core)
    (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "_demote_all",
    ): "fail-closed demotion without core",
    ("workspace-addons/dashboard/src/orch_dashboard/data.py", "load_general"): "reads data.shown(...)",
    (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "slim_row",
    ): "shown ticket (_read_many -> history.shown_json); cuts the history to its tail",
    (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "mark_made_here",
    ): "takes a stored made_here mark off shown lines, no author; the core sets its own (ORCH-4701)",
    (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "_mark_missing_proofs",
    ): "file marks, no author",
    ("workspace-addons/dashboard/src/orch_dashboard/data.py", "add_artifact_marks"): "links, no author",
    (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "_drop_addon_names",
    ): "drops the add-on name, no author",
    (
        "workspace-addons/dashboard/src/orch_dashboard/mobile.py",
        "mark_chat_history",
    ): "shown ticket (data.shown)",
    (
        "workspace-addons/dashboard/src/orch_dashboard/ticketpages.py",
        "slim",
    ): "shown ticket (_shown -> data.shown); cuts the history, reads the done time",
}
# (file, function) -> why it may read a step/ref/plan `by` or another person field (answered_by, wont_by,
# person, description_by) raw. History reads stay under ALLOW.
PERSON_OK = {
    ("workspace/src/orch/people.py", "relay_person"): "the relay's phone record, not a ticket (ORCH-6954)",
    ("workspace/src/orch/people.py", "_relay_silent"): "the relay's phone record, not a ticket",
    ("workspace/src/orch/people.py", "_relay_decides"): "a phone tie of the people list, not a ticket",
    ("workspace/src/orch/cli.py", "_who_answered"): "a question of _show's shown ticket",
    ("workspace/src/orch/startnote.py", "line_recorded"): "compares it with orch's note, shows nothing",
    ("workspace/src/orch/startnote.py", "lines_of"): "compares it with orch's note, shows nothing",
    ("workspace/src/orch/startnote.py", "_said"): "notes an answer orch records, shows nothing",
    (
        "workspace/src/orch/startnote.py",
        "_answer_sum",
    ): "a checksum of the stored answer, shows nobody (ORCH-6679)",
    ("workspace/src/orch/startnote.py", "answered"): "the answer orch writes right now, not a stored one",
    (
        "workspace-addons/browse/src/orch_browse/ask.py",
        "_by_owner",
    ): "questions of history.shown_ticket (_load); acts only when answer_proven holds too (ORCH-6376)",
    (
        "workspace-addons/browse/src/orch_browse/ask.py",
        "_act",
    ): "the actor of the rules log line, a question of history.shown_ticket (ORCH-6376)",
    (
        "workspace/src/orch/tickets_questions.py",
        "itself_open",
    ): "only asks if the answer is still orch's own (agent:)",
    (
        "workspace/src/orch/tickets_questions.py",
        "standing_answer",
    ): "reads history.shown_ticket (its first line): an unproven name is no person (ORCH-4722)",
    (
        "workspace/src/orch/choices.py",
        "yes_given",
    ): "only together with history.answer_proven: a synced or forged yes opens nothing (ORCH-6421)",
    (
        "workspace/src/orch/tickets_status.py",
        "_promise_hint",
    ): "reads history.shown_ticket: an unproven name is no person; only words a refusal (ORCH-6471)",
    (
        "workspace/src/orch/chatpick.py",
        "_phones_of",
    ): "a paired phone's person in the relay devices file (ORCH-4588 @ mention), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "people_waiting",
    ): "a paired phone's or browser's person in the people list (ORCH-6737), not a ticket",
    (
        "workspace/src/orch/dashlogin.py",
        "_alive_sessions",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace/src/orch/dashlogin.py",
        "end_person",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace/src/orch/signin.py",
        "setup_begin",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace/src/orch/signin.py",
        "setup_finish",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace/src/orch/signin.py",
        "_link",
    ): "a sign-in link record's person (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace/src/orch/signin.py",
        "reset",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace/src/orch/signin.py",
        "remove",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/pwlogin.py",
        "_route",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/pwlogin.py",
        "people_get",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/tokenlogin.py",
        "_password_name",
    ): "a sign-in person or session record (ORCH-3035, orch.signin), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/tokenlogin.py",
        "is_owner",
    ): "a sign-in session record's person (ORCH-3948, orch.signin), not a ticket",
    (
        "workspace/src/orch/feed.py",
        "_signin_events",
    ): "a sign-in log entry's person (orch.signin log, ORCH-4231), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/server.py",
        "_activity_viewer",
    ): "a sign-in session record's person (ORCH-4231, orch.signin), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/server.py",
        "_act_caller",
    ): "a sign-in session record's person (ORCH-4981: two people are two callers), not a ticket",
    (
        "workspace/src/orch/signin_relay.py",
        "_recheck",
    ): "a relay sign-in session record's person (ORCH-3033, orch.signin_relay), not a ticket",
    (
        "workspace/src/orch/onesend.py",
        "up",
    ): "wire conversion v1 -> orch.msg/2 of an answer item (message-standard §12.8), not a ticket",
    ("workspace/src/orch/people.py", "remove_from"): "a device record of the people list, not a ticket",
    ("workspace/src/orch/people.py", "who_sent"): "a device record of the people list, not a ticket",
    ("workspace/src/orch/people.py", "owner_phone"): "a device record of the people list, not a ticket",
    ("workspace/src/orch/people.py", "phones_view"): "a device record of the people list, not a ticket",
    ("workspace/src/orch/people.py", "answer_still_ok"): "a device record of the people list, not a ticket",
    ("workspace/src/orch/people.py", "phones_of_writer"): "a device record of the people list, not a ticket",
    ("workspace/src/orch/cli_people.py", "dispatch"): "a device record of the people list, not a ticket",
    ("workspace/src/orch/cli_people.py", "_list_text"): "a phone row of the people list, not a ticket",
    ("workspace/src/orch/phone_inbox.py", "scope"): "a device record of the people list, not a ticket",
    (
        "workspace/src/orch/adapters.py",
        "render",
    ): "v['person'] is the adapter's template value, not a ticket's",
    (
        "workspace/src/orch/relay_questions.py",
        "_answer_by",
    ): "a relay message's body (its own rule), not a ticket",
    (
        "workspace/src/orch/relay_peers.py",
        "_go_counts",
    ): "q is of the ticket _waiting_request / relayask.apply_answers took from history.shown_ticket",
    (
        "workspace/src/orch/relayask.py",
        "_say_not_applied",
    ): "q is of the ticket apply_answers took from history.shown_ticket",
    (
        "workspace/src/orch/relay_questions.py",
        "_is_mine",
    ): "writer-side crash check: compares the raw stored by with what this verdict wrote",
    (
        "workspace/src/orch/relayask.py",
        "choice",
    ): "q is of the ticket every caller took from history.shown_ticket (ORCH-6261)",
    (
        "workspace/src/orch/relayask.py",
        "_decides",
    ): "q is of the ticket every caller took from history.shown_ticket (ORCH-6261)",
    (
        "workspace/src/orch/relayask.py",
        "_apply_one",
    ): "q is of the ticket apply_sends took from history.shown_ticket (ORCH-6261)",
    (
        "workspace-addons/factory/src/orch_factory/authority.py",
        "who",
    ): "CLI JSON (shown); Factory's one reader of answered_by",
    (
        "workspace/src/orch/relay_questions.py",
        "_applied_ticket",
    ): "writer check: did this message's own answer land (compares stored bytes, shows nothing)",
    (
        "workspace/src/orch/tickets.py",
        "_wont_view",
    ): "writer guard: the stored Won't do state before/after an op",
    ("workspace/src/orch/dashlogin.py", "session"): "a dashboard token login's picked profile, not a ticket",
    ("workspace/src/orch/dashlogin.py", "alive"): "a dashboard token login's picked profile, not a ticket",
    ("workspace/src/orch/dashlogin.py", "_public_session"): "a session record's picked profile, not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/tokenlogin.py",
        "person_of",
    ): "a dashboard token login's picked profile, checked against the people list, not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/tokenlogin.py",
        "label_of",
    ): "a sign-in session record's person id (ORCH-3473, orch.personid), not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/tokenlogin.py",
        "list_get",
    ): "a session record's picked profile for Settings > Sign-in, not a ticket",
    (
        "workspace-addons/dashboard/src/orch_dashboard/tokenlogin.py",
        "_shown_sessions",
    ): "a session record's person, to show only their own browsers (ORCH-4980), not a ticket",
    (
        "workspace/src/orch/tickets_questions.py",
        "_reviewer_answer_stored",
    ): "writer guard: does the stored question still hold the Reviewer's answer (ORCH-425 undo)",
}
# (file, function) -> readers that take the shown ticket at their entry (history.shown_ticket / shown_json /
# shown_item, checked below) and read person fields of THAT: the reason says which.
SHOWN = {
    ("workspace/src/orch/phone_first.py", "waiting"): "shown = history.acted_ticket(root, stored) first",
    ("workspace/src/orch/relayask.py", "apply_sends"): "t = history.shown_ticket(root, t) before answered_by",
    (
        "workspace/src/orch/relayask.py",
        "send_reason",
    ): "t = history.shown_ticket(root, tickets.load(...)) first",
    ("workspace/src/orch/reviewer.py", "_itself_rows"): "shown = history.shown_ticket(root, t) first",
    ("workspace/src/orch/relay_space.py", "_person_since"): "reads history.shown_ticket(...) itself",
    (
        "workspace-addons/usage/src/orch_usage/sentence.py",
        "_undo_pass",
    ): "q from history.shown_ticket(root, raw); `raw` only for the proof (history.answer_proven)",
    (
        "workspace/src/orch/webhookcheck.py",
        "decision",
    ): "t = history.shown_ticket(root, tickets.load(...)) before a held call's answered_by is read",
    (
        "workspace/src/orch/reviewer.py",
        "accepted",
    ): "shown = history.shown_ticket(root, t) before a question's answered_by is read",
    (
        "workspace/src/orch/cli_review.py",
        "_answered",
    ): "history.shown_json(root, tickets.list_all(root)) first",
    ("workspace/src/orch/cli_review.py", "_wait"): "history.shown_ticket(root, tickets.load(...)) each poll",
    ("workspace/src/orch/runs_prompt.py", "fresh_prompt"): "ticket = history.shown_ticket(...) first",
    (
        "workspace/src/orch/tickets_prepare.py",
        "worked_since_prepare",
    ): "history.shown_ticket(...) for the steps",
    (
        "workspace/src/orch/tickets_questions.py",
        "new_answers",
    ): "ticket = history.shown_ticket(root, ticket) first",
    ("workspace/src/orch/cli.py", "_show"): "t = history.shown_ticket(...) first",
    (
        "workspace/src/orch/review.py",
        "applies_now_block",
    ): "history.shown_ticket(root, ticket) when root is given",
    (
        "workspace/src/orch/review.py",
        "answered_elsewhere",
    ): "ticket = history.shown_ticket(root, ticket) first",
    (
        "workspace/src/orch/relay_inbox.py",
        "apply_allow_answers",
    ): "t = history.shown_ticket(...); `raw` only for the proof (history.answer_proven)",
    (
        "workspace/src/orch/relay_peers.py",
        "_waiting_request",
    ): "t = history.acted_ticket(root, tickets.load(...)) before answered_by is read (ORCH-2575)",
    (
        "workspace/src/orch/relayask.py",
        "apply_answers",
    ): "t = history.acted_ticket(root, tickets.load(...)) before answered_by is read (ORCH-2575)",
    (
        "workspace/src/orch/groupquestions.py",
        "apply",
    ): "the questions come from history.acted_ticket(root, t) before answered_by is read (ORCH-6913)",
    (
        "workspace-addons/usage/src/orch_usage/sentence.py",
        "act_on_answers",
    ): "t = history.shown_ticket(root, raw) first; `raw` only for the proof (history.answer_proven)",
    (
        "workspace/src/orch/updaterequest.py",
        "_answer",
    ): "t = history.shown_ticket(root, raw) first; `raw` only for the proof (history.answer_proven)",
    (
        "workspace-addons/monitor/src/orch_monitor/trycard.py",
        "_answer",
    ): "shown = history.shown_ticket(root, raw) first; `raw` only for the proof (history.answer_proven)",
    (
        "workspace/src/orch/releasedeploy.py",
        "deploy_answer",
    ): "history.acted_ticket(root, ticket) when root is given (tests pass a recorded ticket)",
    (
        "workspace-addons/pull-requests/src/orch_pull_requests/broken.py",
        "answers",
    ): "tk = history.shown_ticket(root, raw) first; `raw` only for the proof (history.answer_proven)",
    (
        "workspace-addons/pull-requests/src/orch_pull_requests/runner.py",
        "approved_merges",
    ): "t = history.acted_ticket(root, raw) first: only a proven person's Merge counts (ORCH-1118)",
    (
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "space_links",
    ): "history.shown_ticket(root, t) per member when root is given; evidence via evidence_author",
}
SHOWN_CALLS = ("shown_ticket", "shown_json", "shown_item", "acted_ticket")
# The sync add-on is the merge authority: it reads and writes stored bytes by design (its readers of person
# fields are the merge rules in merge.py, vector-tested); every module of it is a writer here.
WRITER_TREES = ("workspace-addons/sync/src/",)


def _sources():
    yield from sorted((REPO / "workspace/src/orch").rglob("*.py"))
    yield from sorted(REPO.glob("workspace-addons/*/src/**/*.py"))


def _const(node, value) -> bool:
    return isinstance(node, ast.Constant) and node.value == value


def _key_read(node, key) -> bool:
    """`x[key]` (load) or `x.get(key, ...)`."""
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        return _const(node.slice, key)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and bool(node.args)
        and _const(node.args[0], key)
    )


def _strip(node):
    """str(x) -> x"""
    while (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str" and node.args
    ):
        node = node.args[0]
    return node


def _by_names(func) -> set[str]:
    """Names assigned from an entry's `by` in this function (also `by, via = str(e.get("by")), ...`)."""
    names = set()
    for node in ast.walk(func):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            pairs = (
                zip(target.elts, node.value.elts, strict=False)
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple)
                else [(target, node.value)]
            )
            for t, v in pairs:
                if isinstance(t, ast.Name) and any(_key_read(x, "by") for x in ast.walk(v)):
                    names.add(t.id)
    return names


def _human_test(node, by_names) -> bool:
    """`<an entry's by>.startswith("human:")` (or a tuple holding a "human..." literal): a stored value
    believed as the person. The command's own actor (args.by, a `by` parameter) is not an entry's."""
    if not (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "startswith"
    ):
        return False
    if not node.args:
        return False
    arg = node.args[0]
    values = arg.elts if isinstance(arg, ast.Tuple) else [arg]
    if not any(
        isinstance(v, ast.Constant) and isinstance(v.value, str) and v.value.startswith("human")
        for v in values
    ):
        return False
    recv = _strip(node.func.value)
    return _key_read(recv, "by") or (isinstance(recv, ast.Name) and recv.id in by_names)


def _evidence_names(func) -> set[str]:
    """Names bound by iterating something that reads `evidence` (for loops and comprehensions)."""
    names = set()
    for node in ast.walk(func):
        pairs = []
        if isinstance(node, ast.For):
            pairs = [(node.target, node.iter)]
        elif isinstance(node, ast.comprehension):
            pairs = [(node.target, node.iter)]
        for target, it in pairs:
            if any(_key_read(x, "evidence") for x in ast.walk(it)) and isinstance(target, ast.Name):
                names.add(target.id)
    return names


def _names(target) -> set[str]:
    return {n.id for n in ast.walk(target) if isinstance(n, ast.Name)}


def _item_names(func, keys) -> set[str]:
    """Names bound from something that reads one of `keys`: loop and comprehension targets over it, and
    plain assignments from it (`plan = t.get("plan")`, `step = next(c for c in t["checklist"] ...)`)."""
    names = set()
    for node in ast.walk(func):
        pairs = []
        if isinstance(node, (ast.For, ast.comprehension)):
            pairs = [(node.target, node.iter)]
        elif isinstance(node, ast.Assign):
            pairs = [(t, node.value) for t in node.targets]
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            pairs = [(node.target, node.value)]
        for target, it in pairs:
            if any(_key_read(x, k) for x in ast.walk(it) for k in keys):
                names |= _names(target)
    return names


# Person fields with their own key: any read of them is a person read.
PERSON_KEYS = ("answered_by", "wont_by", "person", "description_by")
# `by` is a person field on these items (history and evidence have their own rules above).
BY_ITEMS = ("refs", "plan", "checklist")


def violations(path: Path, repo: Path = REPO) -> list[str]:
    rel = path.relative_to(repo).as_posix()
    if rel == OWNER or rel.startswith(WRITER_TREES):
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    owner: dict[int, ast.AST] = {}
    for f in funcs:  # innermost function wins (walk order: outer first, inner later)
        for n in ast.walk(f):
            owner[id(n)] = f
    by_names = {id(f): _by_names(f) for f in funcs}
    for node in ast.walk(tree):
        scope = owner.get(id(node))
        name = scope.name if scope is not None else "<module>"
        if (rel, name) in ALLOW:
            continue
        if _key_read(node, "history"):
            out.append(f"{rel}:{node.lineno} {name}: reads `history` (use history.lines / shown_ticket)")
        elif _human_test(node, by_names.get(id(scope), set())):
            out.append(f"{rel}:{node.lineno} {name}: tests for 'human:' (use history.is_person_line)")
    for f in funcs:
        if (rel, f.name) in ALLOW:
            continue
        person_ok = (rel, f.name) in PERSON_OK or (rel, f.name) in SHOWN
        ev = _evidence_names(f)
        items = _item_names(f, BY_ITEMS)
        for node in ast.walk(f):
            if owner.get(id(node)) is not f:
                continue  # an inner function is checked (and allowlisted) on its own
            if any(_key_read(node, k) for k in PERSON_KEYS):
                if not person_ok:
                    out.append(f"{rel}:{node.lineno} {f.name}: reads a person field raw (use shown_ticket)")
            elif _key_read(node, "by"):
                target = node.value if isinstance(node, ast.Subscript) else node.func.value
                if isinstance(target, ast.Name) and target.id in ev:
                    out.append(f"{rel}:{node.lineno} {f.name}: reads an evidence `by` (use shown_ticket)")
                elif not person_ok and (
                    (isinstance(target, ast.Name) and target.id in items)
                    or any(_key_read(target, k) for k in BY_ITEMS)
                ):
                    out.append(f"{rel}:{node.lineno} {f.name}: reads a step/ref/plan `by` (use shown_ticket)")
    return out


def test_no_reader_reads_person_fields_raw():
    found = [v for p in _sources() for v in violations(p)]
    assert not found, "\n".join(found)


def test_allowlist_has_no_stale_entries():
    """Every allowlisted function exists (a renamed one must not keep a hole open)."""
    missing = []
    for rel, name in (*ALLOW, *PERSON_OK, *SHOWN):
        tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
        if not any(
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name for n in ast.walk(tree)
        ):
            missing.append(f"{rel}:{name}")
    assert not missing, missing


def test_shown_readers_take_the_shown_ticket():
    """A SHOWN entry reads person fields only because it calls history.shown_* itself."""
    wrong = []
    for rel, name in SHOWN:
        tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
        f = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
        if not any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr in SHOWN_CALLS
            and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "history"
            for n in ast.walk(f)
        ):
            wrong.append(f"{rel}:{name}")
    assert not wrong, wrong


def test_the_lint_catches_each_kind(tmp_path):
    src = tmp_path / "bad.py"
    src.write_text(
        "def a(t):\n    return t['history'][-1]\n"
        "def b(t):\n    return t.get('history')\n"
        "def c(h):\n    return str(h.get('by')).startswith('human:')\n"
        "def d(c):\n    return [ev.get('by') for ev in c.get('evidence', [])]\n"
        "def e(c):\n    for ev in c['evidence']:\n        print(ev['by'])\n",
        encoding="utf-8",
    )
    found = violations(src, tmp_path)
    assert len(found) == 5, found


def test_the_lint_catches_every_person_field(tmp_path):
    src = tmp_path / "bad.py"
    src.write_text(
        "def a(q):\n    return q['answered_by']\n"
        "def b(c):\n    return c.get('wont_by')\n"
        "def c(v):\n    return v.get('person')\n"
        "def d(t):\n    return t['description_by']\n"
        "def e(t):\n    return [r.get('by') for r in t.get('refs') or []]\n"
        "def f(t):\n    for i, c in enumerate(t['checklist']):\n        print(c['by'])\n"
        "def g(t):\n    return t['plan']['by']\n"
        "def h(t):\n    plan = t.get('plan') or {}\n    return plan.get('by')\n"
        "def i(t):\n    step = next(c for c in t['checklist'])\n    return step.get('by')\n"
        "def ok(t, args):\n    return args.by, t.get('by'), [h for h in t.get('items', [])]\n",
        encoding="utf-8",
    )
    found = violations(src, tmp_path)
    assert len(found) == 9, found
    assert not [v for v in found if " ok:" in v], found
