"""ORCH-6253: one rule says whether a helper starts on something that came in (orch.startrule). The table is
today's behaviour, every place that starts a helper is named here with the question it asks, and with one kind
switched off its path starts nothing. The paths of the automation loop: its own tests/test_start_rule.py."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from orch import (
    choices,
    config,
    dispatcher,
    inbox_chat,
    inbox_drop,
    managerrights,
    people,
    relay,
    runs,
    runs_live,
    spaces_work,
    startrule,
    startwhen,
    tickets,
)
from orch.startrule import (
    AUTO,
    CLEAN,
    CLOSED,
    DAY,
    FREE,
    IDLE,
    LINE,
    NEVER,
    SENDER,
    STATUS,
    SWITCH,
    TAKES,
    Rule,
    ask,
)

ROOT = Path(__file__).resolve().parents[2]
ME = "human:tester"
GOOD = {
    "sender": True,
    "auto": True,
    "switch": True,
    "running": False,
    "line": None,
    "clean": True,
    "day": True,
}

# ---------------------------------------------------------------- the table

# what each kind looks at today. A change here is a change a person notices: name it in the pull request.
TODAY = {
    "put": (SENDER, AUTO, TAKES, LINE),
    "share": (SENDER, AUTO, TAKES, LINE),
    "phone_share": (SENDER,),
    "space": (SENDER, CLEAN, AUTO, TAKES, LINE, DAY),
    "lead": (SENDER, CLEAN, AUTO, TAKES, LINE, DAY),
    "phone_ticket": (STATUS, SENDER),
    "phone_text": (IDLE,),
    "waiting_text": (SENDER,),
    "made": (STATUS, SENDER, IDLE),
    "queued": (SWITCH, STATUS),
    "in_line": (SENDER,),
    "peer_request": (SENDER,),
    "peer_text": (SWITCH,),
    "peer_moved": (SENDER,),
    "peer_task": (SENDER,),
    "webhook": (STATUS, SWITCH),
    "webhook_released": (IDLE,),
    "answer": (SENDER,),
    "relay_answer": (SENDER, IDLE),
    "try_again": (STATUS,),
    "wait_over": (STATUS,),
    "woken": (),
    "repeat": (STATUS, SWITCH),
    "retry": (STATUS, SWITCH, FREE),
    "hold_over": (STATUS, SWITCH, FREE),
    "pause_over": (STATUS, SWITCH),
    "report": (STATUS, SWITCH),
    "dispatcher": (LINE,),
    "manager": (SENDER, LINE),
    "start": (SENDER,),
}
NOTHING = ("guess", "agent", "point", "outside", "peer_thanks", "peer_closing", "peer_looped")
SAYS_NO = {
    SENDER: {"sender": (False, "not you")},
    AUTO: {"auto": False},
    STATUS: {"status": False},
    SWITCH: {"switch": False},
    IDLE: {"running": True},
    FREE: {"running": True},
    LINE: {"line": "it is in Backlog"},
    CLEAN: {"clean": False},
    DAY: {"day": False},
}


def test_every_kind_looks_at_what_it_looked_at_before():
    assert {k: r.looks for k, r in startrule.RULES.items() if not r.never} == TODAY
    assert sorted(k for k, r in startrule.RULES.items() if r.never) == sorted(NOTHING)


@pytest.mark.parametrize("kind", TODAY)
def test_each_fact_a_kind_looks_at_can_say_no(kind):
    assert ask(kind, {"status": "ready"}, **GOOD)
    for look in TODAY[kind]:
        if look == TAKES:
            continue
        got = ask(kind, {"status": "ready"}, **{**GOOD, **SAYS_NO[look]})
        assert not got and got.code == look and got.why


@pytest.mark.parametrize("kind", TODAY)
def test_a_fact_the_path_does_not_bring_is_a_no(kind):
    """Not brought, or not found out (None): never a start. Only FREE asks for a helper that is known."""
    looks = [x for x in TODAY[kind] if x not in (TAKES, FREE)]
    assert bool(ask(kind, {"status": "ready"})) is (not [x for x in looks if x != STATUS])
    if STATUS in looks:
        assert ask(kind, None, **GOOD).code == STATUS


@pytest.mark.parametrize("kind", NOTHING)
def test_what_starts_nothing_starts_nothing_whatever_the_facts(kind):
    got = ask(kind, {"status": "ready"}, **GOOD)
    assert not got and got.code == NEVER and got.why


def test_a_helper_on_the_ticket_takes_an_inbox_item_and_the_line_is_not_asked():
    asked = []
    got = ask(
        "put",
        {},
        sender=True,
        auto=True,
        running=lambda: True,
        line=lambda: asked.append(1) or "a helper is on it",
    )
    assert got and got.code == TAKES and asked == []


def test_facts_are_asked_in_order_and_only_until_the_first_no():
    asked = []

    def fact(name, value):
        return lambda: asked.append(name) or value

    got = ask("share", {}, sender=fact("sender", True), auto=fact("auto", False), line=fact("line", None))
    assert got.code == AUTO and asked == ["sender", "auto"]
    assert ask("put", {}, closed=True, **GOOD).code == CLOSED


# ---------------------------------------------------------------- every place that starts a helper

# (file, function) -> (who asks for it, the kinds). What came in goes through one of these.
ASKS = {
    ("workspace/src/orch/runs_start.py", "start"): ("start", ("start",)),
    ("workspace/src/orch/inbox_place.py", "put"): (
        "may_start",
        ("point", "share", "phone_share", "put", "guess", "agent"),
    ),
    ("workspace/src/orch/inbox_start.py", "_begin"): ("ask", ("space", "lead")),
    ("workspace/src/orch/runs_live.py", "_start_for_answer"): ("pass_answer", ("answer",)),
    ("workspace/src/orch/runs_live.py", "start_waiting"): ("start_waiting", ("in_line",)),
    ("workspace/src/orch/startwhen.py", "after_answer"): ("after_answer", ("answer",)),
    ("workspace/src/orch/spaces_work.py", "start_woken"): ("start_woken", ("woken",)),
    ("workspace/src/orch/spaces_work.py", "start_or_line"): ("start_woken", ("woken",)),
    ("workspace/src/orch/dispatcher.py", "_pass"): ("candidates", ("dispatcher",)),
    ("workspace/src/orch/managerrights.py", "_start_do"): ("_start_no", ("manager",)),
    ("workspace/src/orch/choices.py", "start_away"): ("start_away", ("made",)),
}
LOOP = "workspace-addons/automation/src/orch_automation/loop.py"
ASKS |= {
    (LOOP, f"Scheduler.{fn}"): (f"Scheduler.{asker}", kinds)
    for fn, asker, kinds in (
        ("retry_starts", "retry_starts", ("retry",)),
        ("held_starts", "held_starts", ("hold_over",)),
        ("close_paused", "close_paused", ("pause_over",)),
        ("act_on_answers", "act_on_answers", ("try_again",)),
        ("tick_ticket", "tick_ticket", ("wait_over", "repeat")),
        ("report_tickets", "report_tickets", ("report",)),
    )
}
# ORCH-6255: one pass starts the helpers for all that waits on the one list; it asks each entry's own kind
READPASS = "workspace-addons/automation/src/orch_automation/readpass.py"
LIST_KINDS = ("phone_ticket", "phone_text", "queued", "peer_text", "peer_task", "relay_answer")
ASKS[(READPASS, "_one")] = ("_may", (*LIST_KINDS, "webhook", "webhook_released"))
# kinds asked where it is decided that nothing starts, or before the start is queued
ALSO = {
    ("workspace/src/orch/inbox_drop.py", "put"): ("outside",),
    ("workspace/src/orch/runs.py", "human_waiting"): ("waiting_text",),
    ("workspace/src/orch/relay_peers.py", "_request_ticket"): ("peer_request",),
    ("workspace/src/orch/inbox_chat.py", "_answer_for_a_wait"): ("peer_moved",),
    (LOOP, "Scheduler._handle"): ("peer_task", "relay_answer"),  # before it goes on the list
    (LOOP, "Scheduler._webhook_calls"): ("webhook",),
}
# not something that came in: a person pressed it, orch goes on with its own work, or it is the way to the
# start itself. All of them meet the kind "start" and the brake, the cap and the limits in runs.start.
PRESSED, OWN, WAY = "a person started it", "orch's own work goes on", "the way to the start"
REST = {
    "workspace/src/orch/autoreview.py": {"act": OWN},
    "workspace/src/orch/cli_run.py": {"dispatch": PRESSED},
    "workspace/src/orch/cli_space.py": {"_lead": PRESSED},
    "workspace/src/orch/devexpert.py": {"_start_top": OWN, "handle_review": OWN},
    "workspace/src/orch/lookreview.py": {"tend": OWN},
    "workspace/src/orch/manager.py": {"start": PRESSED},
    "workspace/src/orch/releasekeeper.py": {"World.new_ticket.go": OWN},
    "workspace/src/orch/renew.py": {"go_on": OWN},
    "workspace/src/orch/reviewer.py": {"_send_back": OWN},
    "workspace/src/orch/runcontinue.py": {"run": PRESSED, "start_later": PRESSED},
    "workspace/src/orch/runs_live.py": {"restart_after_give_up": OWN},
    "workspace/src/orch/inbox_place.py": {"_wake": WAY},  # its callers are starts of their own (WAKES)
    "workspace/src/orch/inbox_drop.py": {"put": "asks inbox_place.may_start, in the other file"},
    "workspace/src/orch/runs_start.py": {"start_prepare": WAY},
    "workspace/src/orch/secreview.py": {"start_helper": OWN},
    "workspace/src/orch/sessions.py": {"new": PRESSED},
    "workspace/src/orch/spacelead.py": {"start": PRESSED},
    "workspace/src/orch/spaces_work.py": {"send": PRESSED, "run_now": PRESSED, "_start_line_locked": PRESSED},
    "workspace/src/orch/tend.py": {
        "_continue": OWN,
        "_restart": OWN,
        "_restart_after_switch": OWN,
        "_resume": OWN,
    },
    "workspace/src/orch/triage.py": {"start": PRESSED},
    "workspace/src/orch/walkcall.py": {"start_helper": OWN},
    "workspace/src/orch/watchdog.py": {"_start": OWN},
    "workspace-addons/skills/src/orch_skills/checkup_core.py": {"start": PRESSED},
    "workspace-addons/dashboard/src/orch_dashboard/actions.py": {
        "_run_start": PRESSED,
        "_session_reopen": PRESSED,
    },
    "workspace-addons/automation/src/orch_automation/actions.py": {"_run_now_helper": PRESSED},
    "workspace-addons/automation/src/orch_automation/fixcheck.py": {"_start": OWN},
    LOOP: {"Scheduler.start_run": WAY, "Scheduler.start_due": WAY},
    "workspace-addons/automation/src/orch_automation/orchcli.py": {"run_start": WAY},
    "workspace-addons/pull-requests/src/orch_pull_requests/checks.py": {"wake": OWN},
    "workspace-addons/factory/src/orch_factory/commands.py": {"idea_act": PRESSED},
    "workspace-addons/factory/src/orch_factory/flow.py": {"crew_start": OWN},
    "workspace-addons/factory/src/orch_factory/watch.py": {"once": OWN},
}
# inbox_place._wake and spacelead.start start a helper for whoever calls them, so a call of one is a start too
WAKES = {("inbox_place", "_wake"), ("spacelead", "start")}
STARTS = {"start_run", "start_due", "run_start", "start_prepare", "start_live"}


def _is_start(node: ast.AST) -> bool:
    if isinstance(node, (ast.Call, ast.List)):
        words = [
            a.value if isinstance(a, ast.Constant) else None
            for a in (node.args if isinstance(node, ast.Call) else node.elts)
        ]
        if any(words[i : i + 2] == ["run", "start"] for i in range(len(words))):
            return True
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    if isinstance(f, ast.Name):
        return f.id in STARTS or f.id == "_wake" and len(node.args) == 4  # inbox_place's own, not tend's
    if not isinstance(f, ast.Attribute):
        return False
    if isinstance(f.value, ast.Name) and (f.value.id, f.attr) in WAKES:
        return True
    return f.attr in STARTS or f.attr == "start" and isinstance(f.value, ast.Name) and f.value.id == "runs"


def _asked(node: ast.AST) -> str | None:
    """The kind of a startrule.ask("<kind>", ...) call; "*" when it is worked out there."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "ask"):
        return None
    if not (isinstance(node.func.value, ast.Name) and node.func.value.id == "startrule"):
        return None
    return node.args[0].value if isinstance(node.args[0], ast.Constant) else "*"


def _walk(node: ast.AST, inside: tuple, starts: set, asks: dict) -> None:
    for child in ast.iter_child_nodes(node):
        named = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        where = (*inside, child.name) if named else inside
        if _is_start(child):
            starts.add(".".join(where))
        if kind := _asked(child):
            asks.setdefault(".".join(where), set()).add(kind)
        _walk(child, where, starts, asks)


@pytest.fixture(scope="module")
def tree():
    starts, asks = set(), {}
    for base in (ROOT / "workspace/src/orch", *sorted((ROOT / "workspace-addons").glob("*/src"))):
        for p in sorted(base.rglob("*.py")):
            text = p.read_text(encoding="utf-8")
            if "start" not in text:
                continue
            name, here, said = p.relative_to(ROOT).as_posix(), set(), {}
            _walk(ast.parse(text), (), here, said)
            starts |= {(name, fn) for fn in here}
            asks |= {(name, fn): kinds for fn, kinds in said.items()}
    return starts, asks


def test_every_place_that_starts_a_helper_is_named_with_what_it_asks(tree):
    """A new way to a start fails here: give it a kind in startrule.RULES and ask it, or say why none is
    needed."""
    starts, _ = tree
    rest = {(f, fn) for f, fns in REST.items() for fn in fns}
    assert starts - set(ASKS) - rest == set(), "a start that does not say what it asks"
    assert (set(ASKS) | rest) - starts == set(), "named here, but it starts nothing any more"
    assert not set(ASKS) & rest


def test_the_places_named_really_ask_the_rule(tree):
    _, asks = tree
    for (file, fn), (asker, kinds) in ASKS.items():
        said = asks.get((file, asker), set())
        assert "*" in said or set(kinds) <= said, f"{file} {fn}: {asker} does not ask {kinds}"
    for (file, fn), kinds in ALSO.items():
        said = asks.get((file, fn), set())
        assert "*" in said or set(kinds) <= said, f"{file} {fn} does not ask {kinds}"


def test_no_kind_is_left_that_nobody_asks():
    named = {k for _, kinds in ASKS.values() for k in kinds} | {k for kinds in ALSO.values() for k in kinds}
    assert set(startrule.RULES) - named == {
        "peer_thanks",
        "peer_closing",
        "peer_looped",
    }  # relay.py takes their reason
    assert relay.THANKS_WHY == startrule.RULES["peer_thanks"].never
    assert relay.CLOSING_WHY == startrule.RULES["peer_closing"].never
    assert relay.LOOP_WHY == startrule.RULES["peer_looped"].never


# ---------------------------------------------------------------- each core path, with its kind switched off


@pytest.fixture
def block(monkeypatch):
    """Switch one kind off. A path that starts a helper all the same goes around the rule."""

    def off(kind):
        was = startrule.RULES[kind]
        assert not was.never
        monkeypatch.setitem(startrule.RULES, kind, Rule(was.what, never="switched off by the test"))

    return off


@pytest.fixture
def started(monkeypatch):
    calls = []

    def fake(root, tid, by, **kw):
        calls.append(tid)
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _ticket(proj, title="Kitchen", status="ready", **more):
    t = tickets.load(proj, tickets.create(proj, title, ME)["id"])
    t.update(status=status, **more)
    tickets.save(proj, t)
    return t["id"]


BOTH = pytest.mark.parametrize("off", [False, True], ids=["as today", "switched off"])


@BOTH
@pytest.mark.parametrize("way", ["put", "share"])
def test_an_inbox_item(proj, started, block, off, way):
    config.set_dispatcher(proj, True, ME)
    tid = _ticket(proj)
    if off:
        block("phone_share" if way == "share" else way)
    if way == "put":
        batch = inbox_drop.drop(proj, [], text="paint it green", by=ME)["batch"]
        r = inbox_drop.put(proj, [batch], tid, how="person", by=ME)
    else:
        msg = {
            "id": "m_01ABCDEFGHJKMNPQRSTVWXYZ00",
            "from": "ph_abcdefgh",
            "ticket": tid,
            "body": {"drop": True, "text": "paint it green"},
        }
        r = inbox_drop.from_phone(proj, msg, "Ada", lambda a: b"", by="human:phone")["put"]
        # ORCH-6254: queued as the person's words; the automation starts the helper, as for a phone text
        assert len(runs.human_waiting(proj, tid)) == (0 if off else 1) and started == []
        assert r["started"] == ("" if off else "queued")
    if way == "put":
        assert started == ([] if off else [tid])
    assert r.get("why_not") == ("switched off by the test" if off else None)


def test_a_mail_and_a_closed_ticket_keep_their_words(proj, started):
    config.set_dispatcher(proj, True, ME)

    def mail(n):
        return inbox_drop.drop(proj, [], text=f"order {n}", source="mail", frm="a@example.com", by="agent:x")

    r = inbox_drop.put(proj, [mail(1)["batch"]], _ticket(proj), how="person", by=ME)
    assert r["why_not"] == "from outside: a helper starts only when you press Start"
    done = _ticket(proj, "Old", "done")
    r = inbox_drop.put(proj, [mail(2)["batch"]], done, how="person", by=ME, to_closed=True)
    assert r["why_not"] == "the ticket is closed"
    assert started == []


@BOTH
def test_a_new_ticket_whose_page_is_gone(proj, started, block, off):
    tid = _ticket(proj, status="open", choices={"state": "set", "at": tickets.now()})
    if off:
        block("made")
    assert choices.start_away(proj, tid, ME, 0) is (not off)
    assert started == ([] if off else [tid])


@BOTH
def test_words_that_wait_for_a_helper(proj, block, off):
    tid = _ticket(proj)
    runs.pending_add(proj, tid, ME, "message", "make it blue")
    if off:
        block("waiting_text")
    assert len(runs.human_waiting(proj, tid)) == (0 if off else 1)


@BOTH
def test_a_start_that_waited_in_line(proj, started, block, off, monkeypatch):
    tid = _ticket(proj)
    monkeypatch.setattr(runs_live, "may_start", lambda *a, **k: None)
    monkeypatch.setattr(runs_live, "_line_limit", lambda *a: None)
    runs_live._queue_for_slot(proj, tid, ME, "start it")
    if off:
        block("in_line")
    assert runs_live.start_waiting(proj) == started == ([] if off else [tid])


@BOTH
def test_an_answer(proj, block, off, monkeypatch):
    tid, resumed = _ticket(proj), []
    monkeypatch.setattr(runs_live, "resume_after_answer", lambda root, t, q, by: resumed.append(t))
    if off:
        block("answer")
    runs_live.pass_answer(proj, tid, {"id": "q1", "text": "Blue?", "answer": "yes"}, ME)
    assert resumed == ([] if off else [tid])


@BOTH
def test_start_anyway_after_a_wait_that_cannot_end(proj, started, block, off):
    tid = _ticket(proj)
    if off:
        block("answer")
    q = {"id": "q1", "answer": startwhen.START, "action": {"start_when": {"ref": "ORCH-9", "why": "dropped"}}}
    startwhen.after_answer(proj, tid, q, ME)
    assert started == ([] if off else [tid])


@BOTH
def test_a_wait_that_is_over(proj, started, block, off):
    tid = _ticket(proj)
    if off:
        block("woken")
    said = spaces_work.start_woken(proj, tid, runs_live.AUTOMATION_BY, {})
    assert started == ([] if off else [tid])
    assert said == ("it could not start: switched off by the test" if off else "run r_fresh0001")


@BOTH
def test_a_new_request_of_a_workspace(proj, block, off, monkeypatch):
    monkeypatch.setattr(relay, "may_give_tasks", lambda root, frm: True)
    if off:
        block("peer_request")
    msg = {"id": "m_1", "type": "text", "from": "ws_aaaaaaaaaa", "body": {"text": "Count the cups"}}
    for _ in range(2):  # the second time as after a crash: the ticket is found again
        tid, question = relay._request_ticket(proj, msg, "Kitchen", "Count the cups", "agent:relay")
        cards = [q["id"] for q in tickets.load(proj, tid)["questions"]]
        assert cards == ([question] if off else []) and bool(question) is off  # off: it waits for the OK


@BOTH
def test_a_message_moved_to_a_waiting_ticket(proj, block, off):
    t = {
        "id": "t_abcdef",
        "status": "waiting",
        "waiting_on": {"kind": "external", "ref": "x"},
        "questions": [],
    }
    if off:
        block("peer_moved")
    item = {"source": "workspace", "from": "ws_aaaaaaaaaa"}
    assert inbox_chat._answer_for_a_wait(proj, item, t, ME) is (not off)


@BOTH
def test_the_dispatcher_and_the_manager(proj, block, off):
    tid = _ticket(proj)
    if off:
        block("dispatcher")
        block("manager")
    assert [c["ticket"] for c in dispatcher.candidates(proj)] == ([] if off else [tid])
    why = managerrights._start_no(proj, tickets.load(proj, tid), {})
    assert why == ("switched off by the test" if off else None)


def test_every_start_meets_the_rule_whoever_asked(proj, block, monkeypatch):
    """The floor: also a start no list above knows, and one a person without the right asks for."""
    tid = _ticket(proj)
    monkeypatch.setattr(people, "start_allowed", lambda *a: (False, "Bo may not start work here"))
    with pytest.raises(runs.Refused, match="Bo may not start work here. Someone who may start work can"):
        runs.start(proj, tid, ME)
    monkeypatch.setattr(people, "start_allowed", lambda *a: (True, None))
    block("start")
    with pytest.raises(runs.Refused, match="switched off by the test"):
        runs.start(proj, tid, ME)
