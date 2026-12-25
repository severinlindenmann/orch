"""Review stack data: cards on questions, reviewed copies, the stack, answers kept on the ticket."""

import json

import pytest
from conftest import ensure_keys

from orch import history, review, tickets
from orch.errors import Refused

ME = "human:severin"


def _raw(root, tid):
    return json.loads(tickets.ticket_path(root, tid).read_text(encoding="utf-8"))


@pytest.fixture
def tk(proj):
    ensure_keys(proj)
    t = tickets.create(proj, "Home layout", ME)
    return proj, t["id"]


CHOICE = {
    "kind": "choice",
    "title": "Home: which layout?",
    "then": "The helper builds the one you pick.",
    "preview": {
        "type": "options",
        "options": [
            {"id": "A", "title": "As today"},
            {"id": "B", "title": "Recent first"},
            {"id": "C", "title": "Questions first"},
        ],
    },
}
DRAFT = {"kind": "draft", "title": "New block", "then": "The helper builds it.", "ok_label": "Build it"}


def _ask(root, tid, card, text="Which one?", options=()):
    card, shown = review.prepare_card(root, tid, card)
    _, q = tickets.ask(root, tid, text, list(options), None, "agent:claude", card=card, shown=shown)
    return q


# 1. old questions keep their fingerprints
def test_old_question_digest_and_answer_mark_are_unchanged(proj):
    q = {"id": "q1", "text": "Send it now?", "options": ["Yes", "No"], "recommended": "Yes",
         "answer": None, "answered_by": None, "via": None}  # fmt: skip
    assert tickets.question_digest(q) == "58f5c6f88646d37f8fd3cb11cd9c4eebfc037d9f6d8d29eecdc2c45ca050d875"
    a = {"id": "q2", "text": "Ok?", "options": [], "recommended": None, "answer": "Yes",
         "answered_by": "human:me", "via": "cli", "at": "2026-11-15T10:00:00Z"}  # fmt: skip
    assert history._digest("answers", a) == "7119b7e14911468501fcbc9f60a408ec08bfdcf3b6e4b3b7624c414a5324260f"
    # present only when set: a card changes the digest, replaced_by never does
    assert tickets.question_digest({**q, "card": {"kind": "draft"}}) != tickets.question_digest(q)
    d = {"action": "approve", "replaced_by": None}
    assert history._digest("answers", {**a, "decision": d}) != history._digest("answers", a)
    assert history._digest("answers", {**a, "decision": d}) == history._digest(
        "answers", {**a, "decision": {**d, "replaced_by": "q9"}}
    )
    assert history._digest("answers", {**a, "decision": {"replaced_by": "q9"}}) == history._digest(
        "answers", a
    )


# 2. answers on cards are bound under sync
def test_card_answer_is_bound_under_sync(tk):
    root, tid = tk
    history.enable_sync(root, adopt=True)
    q = _ask(root, tid, DRAFT)
    review.decide(root, tid, q["id"], "ok", by=ME, via="cli", digest=tickets.question_digest(q), person=True)
    shown = history.shown_ticket(root, _raw(root, tid))
    got = shown["questions"][0]
    assert got["answered_by"] == ME and got["decision"]["action"] == "approve"
    assert got["answer"] == "Build it"

    def plant(d):  # rewrite what was decided: no longer the answer core recorded
        d["questions"][0]["decision"]["action"] = "dont"

    t = _raw(root, tid)
    plant(t)
    tickets.ticket_path(root, tid).write_text(json.dumps(t), encoding="utf-8")
    assert history.shown_ticket(root, _raw(root, tid))["questions"][0]["answered_by"] == history.SYNC_BY


# 3. a changed answer appends, never overwrites
def test_change_appends_entry_and_marks_old(tk):
    root, tid = tk
    q = _ask(root, tid, CHOICE, options=["A", "B", "C"])
    first = review.decide(root, tid, q["id"], "ok", "B", by=ME, via="phone")
    assert first["answer"] == "Use B" and first["decision"]["picked"] == "B"
    new = review.change(
        root, tid, q["id"], "talk", "C", {"changes": ["Put the questions on top."]}, by=ME, via="dashboard"
    )
    t = tickets.load(root, tid)
    old, cur = t["questions"][0], t["questions"][1]
    assert cur["id"] == new["id"] == "q2"
    assert cur["decision"]["replaces"] == "q1" and old["decision"]["replaced_by"] == "q2"
    assert old["answer"] == "Use B" and old["decision"]["action"] == "use"  # nothing overwritten
    assert cur["card"] == old["card"] and cur["shown"] == old["shown"]
    assert cur["answer"] == "Use C with 1 change: Put the questions on top."
    assert t["history"][-1]["text"] == "Answered q2: " + cur["answer"]
    with pytest.raises(Refused):  # the first answer is already replaced
        review.change(root, tid, q["id"], "no", by=ME, via="cli")


def test_a_changed_answer_still_goes_to_the_sub_tickets_helper_that_asked(tk):
    """ORCH-5659: the new entry keeps from_ticket, so the changed answer reaches the helper that asked."""
    from orch import runs_live

    root, tid = tk
    sub = tickets.create(root, "Upload the build", ME, parent=tid)["id"]
    card, shown = review.prepare_card(root, tid, CHOICE)
    ask = {"card": card, "shown": shown, "from_ticket": sub}
    _, q = tickets.ask(root, tid, "Which one?", ["A", "B", "C"], None, "agent:claude", **ask)
    assert q["from_ticket"] == sub
    review.decide(root, tid, q["id"], "ok", "B", by=ME, via="phone")
    new = review.change(root, tid, q["id"], "ok", "C", by=ME, via="dashboard")
    assert new["from_ticket"] == sub and tickets.load(root, tid)["questions"][1]["from_ticket"] == sub
    assert runs_live.answer_target(root, tid, new) == sub


def test_answered_twice_and_agents_are_refused(tk):
    root, tid = tk
    q = _ask(root, tid, DRAFT)
    with pytest.raises(Refused):
        review.decide(root, tid, q["id"], "ok", by="human:x", via="Not A Word", person=True)
    with pytest.raises(Refused):
        review.decide(
            root, tid, q["id"], "talk", by=ME, via="cli", person=True
        )  # words alone never approve, no text
    review.decide(root, tid, q["id"], "no", by=ME, via="cli", person=True)
    assert tickets.load(root, tid)["questions"][0]["answer"] == "Don't do"
    with pytest.raises(Refused):
        review.decide(root, tid, q["id"], "ok", by=ME, via="cli", person=True)


def test_stale_digest_is_refused(tk):
    root, tid = tk
    q = _ask(root, tid, DRAFT)
    with pytest.raises(Refused):
        review.decide(root, tid, q["id"], "ok", by=ME, via="cli", digest="0" * 64)
    assert tickets.load(root, tid)["questions"][0]["answer"] is None


# 4. check cards
def _in_review(root, tid):
    tickets.check_add(root, tid, "Write it", "agent:claude")
    tickets.check_done(
        root, tid, "c1", ['{"type":"note","ref":"wrote it"}'], "agent:claude"
    )  # open: Looks good is off
    tickets.set_status(root, tid, "review", "agent:claude")


def test_check_approve_makes_ticket_done(tk):
    root, tid = tk
    _in_review(root, tid)
    (item,) = [c for c in review.stack(root) if c["kind"] == "check"]
    assert item["id"] == f"core:review:{tid}"
    e = review.decide(root, tid, "review", "ok", by=ME, via="dashboard", digest=item["digest"])
    t = tickets.load(root, tid)
    assert t["status"] == "done" and "verdicts" not in t
    assert e["card"]["kind"] == "check" and e["decision"]["action"] == "approve" and e["answer"] == "Close it"
    assert t["questions"][-1]["answered_by"] == ME


def test_check_card_says_what_each_button_does(tk):
    """ORCH-585, ORCH-2593 (draft C): each button says what it does (Close it starts nothing more, Keep
    working starts a helper in this ticket), the card says what is left and suggests the fitting button; the
    record keeps only what happened."""
    root, tid = tk
    _in_review(root, tid)
    card = review.check_card(tickets.load(root, tid), root)
    assert card["then"] == "The ticket is done. Nothing else starts."
    assert (card["ok_label"], card["no_label"]) == ("Close it", "Keep working")
    assert card["no_then"] == "A helper starts on it in this ticket."
    assert card["left"]["tone"] == "ok" and card["suggest"] == "ok"
    review.decide(root, tid, "review", "ok", by=ME, via="cli")
    block = review.applies_now_block(tickets.load(root, tid), root)
    assert "Close it. The ticket is done. Nothing else starts." in block
    assert "Keep working" not in block


def test_check_card_with_uncovered_done_when_says_nothing_is_made(tk):
    root, tid = tk
    _in_review(root, tid)
    t = tickets.load(root, tid)
    t["done_when"] = "A part no task covers."
    card = review.check_card(t, root)
    assert card.get("need") == "A part you asked for may be missing"
    assert card["then"].startswith("The ticket is done as it is. The missing part is dropped")


def test_check_verdict_needs_a_person(tk):
    root, tid = tk
    _in_review(root, tid)
    with pytest.raises(Refused):
        review.decide(root, tid, "review", "ok", by="agent:x", via="cli")
    assert tickets.load(root, tid)["status"] == "review"
    review.decide(root, tid, "review", "ok", by=ME, via="cli")
    assert tickets.load(root, tid)["status"] == "done"


def test_check_send_back_asks_for_changes(tk):
    root, tid = tk
    _in_review(root, tid)
    with pytest.raises(Refused):
        review.decide(root, tid, "review", "no", by=ME, via="cli")  # a note is needed
    note = {"changes": ["Shorter."]}
    e = review.decide(root, tid, "review", "no", note=note, by=ME, via="cli")
    t = tickets.load(root, tid)
    assert t["status"] != "review" and t["status"] != "done"
    assert any(c.get("origin") == "change_request" and c["text"] == "Shorter." for c in t["checklist"])
    assert e["decision"]["action"] == "send_back" and e["answer"] == "Keep working: Shorter."
    block = review.applies_now_block(t, root)
    assert "Keep working. The helper makes a new version." in block
    assert "The ticket is done." not in block


def test_check_with_old_digest_is_refused(tk):
    root, tid = tk
    _in_review(root, tid)
    with pytest.raises(Refused):
        review.decide(root, tid, "review", "ok", by=ME, via="cli", digest="f" * 64)
    assert tickets.load(root, tid)["status"] == "review"


# 5. reviewed copies
def test_copy_is_content_addressed_and_detects_change(tk):
    root, tid = tk
    (root / "shot.png").write_bytes(b"png-bytes")
    (root / "page.html").write_text("<p>hi</p>")
    a = review.copy_reviewed(root, tid, ["shot.png", "page.html"])
    b = review.copy_reviewed(root, tid, ["page.html", "shot.png"])
    assert a == b and a["copy"].startswith("reviewed/") and set(a["files"]) == {"shot.png", "page.html"}
    folder = root / ".orch" / "tickets" / tid / a["copy"]
    assert (folder / "shot.png").read_bytes() == b"png-bytes"
    assert review.changed_files(root, tid, a) == []
    (folder / "shot.png").write_bytes(b"evil")
    assert review.changed_files(root, tid, a) == ["shot.png"]
    (root / "shot.png").write_bytes(b"other")  # other bytes: another folder
    assert review.copy_reviewed(root, tid, ["shot.png"])["copy"] != a["copy"]
    assert review.changed_files(root, tid, {**a, "files": {"x.png": "0" * 64}}) == ["x.png"]


def test_copy_refuses_links_oversize_and_unknown_types(tk, monkeypatch):
    root, tid = tk
    (root / "a.png").write_bytes(b"x")
    (root / "run.exe").write_bytes(b"x")
    (root / "link.png").symlink_to(root / "a.png")
    for bad in (
        "run.exe",
        "link.png",
        "missing.png",
        "../a.png",
        ".orch/state.json",
        "https://x.example/a.png",
    ):
        with pytest.raises(Refused):
            review.copy_reviewed(root, tid, [bad])
    monkeypatch.setattr(review, "MAX_FILE", 4)
    (root / "big.png").write_bytes(b"123456")
    with pytest.raises(Refused, match="MB"):
        review.copy_reviewed(root, tid, ["big.png"])
    monkeypatch.setattr(review, "MAX_FILE", 100)
    monkeypatch.setattr(review, "MAX_TOTAL", 4)
    (root / "b.png").write_bytes(b"yyyy")
    with pytest.raises(Refused):
        review.copy_reviewed(root, tid, ["a.png", "b.png"])


def test_validate_card_and_prepare_rewrites_refs(tk):
    root, tid = tk
    (root / "d.html").write_text("<p>d</p>")
    card, shown = review.prepare_card(
        root, tid, {"kind": "draft", "title": "T", "then": "x", "preview": {"type": "page", "src": "d.html"}}
    )
    assert card["preview"]["src"] == shown["copy"] + "d.html" and review.changed_files(root, tid, shown) == []
    for bad in (
        {"kind": "nope", "title": "T", "then": "x"},
        {"title": "T", "then": "x"},
        {"kind": "draft", "title": "T"},
        {"kind": "draft", "title": "T", "then": "x", "open": "javascript:alert(1)"},
        {"kind": "draft", "title": "T", "then": "x", "preview": {"type": "video", "src": "a.mp4"}},
        {
            "kind": "draft",
            "title": "T",
            "then": "x",
            "preview": {"type": "page", "src": "http://evil/x.html"},
        },
        {
            "kind": "draft",
            "title": "T",
            "then": "x",
            "preview": {"type": "img", "src": "data:image/png;base64,AA"},
        },
        {"kind": "choice", "title": "T", "then": "x"},
        {"kind": "draft", "title": "T" * 300, "then": "x"},
        {"kind": "draft", "title": "T", "then": "x", "preview": {"type": "doc", "paras": ["p"] * 60}},
    ):
        with pytest.raises(Refused):
            review.validate_card(bad)


# 6. the stack, summaries, the helper block
def test_stack_lists_cards_checks_and_plain_questions(tk):
    root, tid = tk
    other = tickets.create(root, "Other", ME)["id"]
    _ask(root, tid, CHOICE, options=["A", "B", "C"])
    tickets.ask(root, other, "Send it now?", ["Yes", "No"], "Yes", "agent:claude")
    t3 = tickets.create(root, "Survey", ME)["id"]
    _in_review(root, t3)
    items = review.stack(root)
    ids = {i["id"] for i in items}
    assert ids == {f"core:q:{tid}:q1", f"core:q:{other}:q1", f"core:review:{t3}"}
    by_id = {i["id"]: i for i in items}
    card_item = by_id[f"core:q:{tid}:q1"]
    assert card_item["kind"] == "choice" and card_item["card"]["preview"]["options"][2]["id"] == "C"
    assert card_item["digest"] == tickets.question_digest(tickets.load(root, tid)["questions"][0])
    plain = by_id[f"core:q:{other}:q1"]
    assert (
        plain["options"] == ["Yes", "No"] and plain["card"]["kind"] == "choice" and len(plain["digest"]) == 64
    )
    assert by_id[f"core:review:{t3}"]["kind"] == "check"
    # a plain question answered the old way keeps its plain answer text
    q = review.decide(root, other, "q1", "ok", "Yes", by=ME, via="cli", digest=plain["digest"])
    assert q["answer"] == "Yes" and q["decision"]["picked"] == "Yes"
    assert {i["id"] for i in review.stack(root)} == ids - {f"core:q:{other}:q1"}


def test_stack_marks_only_plain_reversible_questions_one_tap(tk):
    """ORCH-1847: a plain single-choice question is answered in Review with one tap, like Home; a card, an
    add-on kind, an action, a phone scope, too many options or risky words keep pick-then-confirm."""
    root, tid = tk

    def tap(text, options, **kw):
        t = tickets.create(root, "T " + text[:20], ME)["id"]
        tickets.ask(root, t, text, options, options[0] if options else None, "agent:claude", **kw)
        return {i["ticket"]: i for i in review.stack(root)}[t]["one_tap"]

    supplier = "The supplier can deliver on Tuesday or Thursday. Which day?"
    assert tap(supplier, ["Tuesday", "Thursday"]) is True
    assert tap("Which colour for the header?", ["Blue", "Green", "Grey", "Sand"]) is True
    _ask(root, tid, CHOICE, options=["A", "B", "C"])
    assert {i["ticket"]: i for i in review.stack(root)}[tid]["one_tap"] is False  # a card question
    assert tap("Start 'Services'?", ["Start", "Not now"], kind="factory:start") is False
    assert tap("Which one?", ["A", "B", "C", "D", "E"]) is False
    assert tap("Which one?", ["Only"]) is False
    assert tap("Pay the invoice of 400 CHF today?", ["Yes", "No"]) is False
    assert tap("Send the offer to the client?", ["Yes", "No"]) is False
    assert tap("Merge the pull request?", ["Merge", "Wait"]) is False
    assert tap("Start the helper now?", ["Yes", "Later"]) is False
    assert tap("Delete the old files?", ["Yes", "No"]) is False


def test_one_tap_answer_is_the_plain_ticket_answer_home_reads(tk):
    """ORCH-1847: the one tap records the existing ticket answer once; Home and Review drop it together."""
    from orch import needs

    root, tid = tk
    q = "The supplier can deliver on Tuesday or Thursday. Which day?"
    tickets.ask(root, tid, q, ["Tuesday", "Thursday"], "Tuesday", "agent:claude")
    item = review.stack(root)[0]
    assert item["one_tap"] is True
    assert {r["id"] for r in needs.core_rows(root) if r.get("answer")} == {item["id"]}
    q = review.decide(root, tid, "q1", "ok", "Thursday", by=ME, via="dashboard", digest=item["digest"])
    assert q["answer"] == "Thursday" and q["answered_by"] == ME
    assert review.stack(root) == [] and [r for r in needs.core_rows(root) if r.get("answer")] == []
    with pytest.raises(Refused):  # a second tap (another tab) never records a second answer
        review.decide(root, tid, "q1", "ok", "Tuesday", by=ME, via="dashboard", digest=item["digest"])
    assert [x["answer"] for x in tickets.load(root, tid)["questions"]] == ["Thursday"]


def test_stack_lists_add_on_questions_like_home(tk):
    """ORCH-63: a Factory start question (an add-on's own kind) is on Home (orch needs) AND a Review card, and
    picking Start there records the plain answer Factory reads (answer "Start", by a person)."""
    from orch import needs

    root, tid = tk
    tickets.ask(
        root,
        tid,
        "Start 'Services'?",
        ["Start", "Edit", "Not now"],
        "Start",
        "agent:claude",
        kind="factory:start",
    )
    card_ids = {i["id"] for i in review.stack(root)}
    home_ids = {r["id"] for r in needs.core_rows(root) if r.get("answer")}
    assert card_ids == home_ids == {f"core:q:{tid}:q1"}
    item = review.stack(root)[0]
    assert item["options"] == ["Start", "Edit", "Not now"] and item["card"]["kind"] == "choice"
    q = review.decide(root, tid, "q1", "ok", "Start", by=ME, via="dashboard", digest=item["digest"])
    assert q["answer"] == "Start" and q["kind"] == "factory:start" and q["answered_by"] == ME
    assert review.stack(root) == []


def test_stack_groups_by_ticket_then_task_and_says_about(tk, monkeypatch):
    root, tid = tk  # "Home layout"
    other = tickets.create(root, "Round two", ME)["id"]
    stamps = iter(f"2026-11-15T10:{i:02d}:00Z" for i in range(60))
    monkeypatch.setattr(tickets, "now", lambda: next(stamps))
    ids = {}

    def ask(ticket, text, check=None):
        _, q = tickets.ask(root, ticket, text, ["Yes", "No"], "Yes", "agent:claude", check=check)
        ids[text] = f"core:q:{ticket}:{q['id']}"

    _, c1 = tickets.check_add(root, tid, "Pick the " + "very long title " * 12, "agent:claude")
    _, c2 = tickets.check_add(root, tid, "Header\ncolour", "agent:claude")
    _, d1 = tickets.check_add(root, other, "Footer", "agent:claude")
    ask(tid, "plain-1")  # oldest, no task
    ask(other, "other-footer", d1["id"])  # the other ticket's first card is newer than plain-1
    ask(tid, "t2-first", c2["id"])
    ask(tid, "t1-late", c1["id"])
    ask(tid, "plain-2")
    ask(other, "other-plain")
    items = review.stack(root)
    assert [i["id"] for i in items] == [
        ids[k] for k in ("t1-late", "t2-first", "plain-1", "plain-2", "other-footer", "other-plain")
    ]
    by_id = {i["id"]: i for i in items}
    long = by_id[ids["t1-late"]]["about"]
    assert len(long) <= review.ABOUT_MAX and long.endswith("\u2026") and long.startswith("Pick the very long")
    assert by_id[ids["t2-first"]]["about"] == "Header colour"  # one line
    assert "about" not in by_id[ids["plain-1"]] and "about" not in by_id[ids["other-plain"]]
    assert by_id[ids["other-footer"]]["about"] == "Footer"
    # about is not on the wire card and does not change the digest
    assert "about" not in by_id[ids["t2-first"]]["card"]


def test_summary_and_applies_now_block(tk):
    root, tid = tk
    assert (
        review.summary(
            {
                "action": "use_with_changes",
                "picked": "C",
                "changes": ["Questions on top.", "Month in the heading."],
            }
        )
        == "Use C with 2 changes: Questions on top; Month in the heading."
    )
    assert review.summary({"action": "approve"}, {"ok_label": "Build it"}) == "Build it"
    assert review.summary({"action": "none_of_these"}) == "None of these"
    q = _ask(root, tid, CHOICE, text="Home: which layout?", options=["A", "B", "C"])
    review.decide(root, tid, q["id"], "ok", "B", by=ME, via="phone")
    review.change(
        root, tid, q["id"], "talk", "C",
        {"changes": ["Put the questions on top of the list.", "Show the month in the heading."]},
        by=ME, via="dashboard",
    )  # fmt: skip
    block = review.applies_now_block(tickets.load(root, tid), root)
    key = tickets.load(root, tid)["key"]
    assert block.startswith(f"What applies now ({key})\nUse option C (Questions first) WITH 2 CHANGES.")
    assert "  1. Put the questions on top of the list.\n  2. Show the month in the heading." in block
    assert "Not allowed by this answer: publishing, sending, anything outside " + key in block
    assert review.applies_now_block(tickets.load(root, tickets.create(root, "Empty", ME)["id"])) == ""


def test_card_question_keeps_agent_blocking(tk):
    root, tid = tk
    _ask(root, tid, DRAFT)
    q = tickets.load(root, tid)["questions"][0]
    assert q.get("kind") is None and tickets._open_questions(tickets.load(root, tid)) == ["q1"]
    assert q["card"]["kind"] == "draft" and q["shown"]["digest"]


def test_plan_ready_card_shows_goal_not_included_and_steps(tk):
    root, tid = tk
    tickets.set_plan(root, tid, "A faster home page", "The phone app", "agent:claude")
    tickets.create(root, "Cache the list", ME, parent=tid)
    tickets.create(root, "Measure it", ME, parent=tid)
    _, q = tickets.ask(root, tid, "Plan ready", ["Start work", "Change a step"], "Start work", "agent:claude")
    item = next(i for i in review.stack(root) if i["id"] == f"core:q:{tid}:q1")
    why = item["card"]["why"]
    assert "Home layout" in why and "Goal: A faster home page" in why and "Not included: The phone app" in why
    assert "1. Cache the list" in why and "2. Measure it" in why
    assert item["digest"] == tickets.question_digest(tickets.load(root, tid)["questions"][0])  # render only
    other = tickets.create(root, "Other", ME)["id"]
    tickets.ask(root, other, "Send it now?", ["Yes", "No"], "Yes", "agent:claude")
    plain = next(i for i in review.stack(root) if i["id"] == f"core:q:{other}:q1")
    assert "why" not in plain["card"]


def test_check_card_unmatched_part_with_all_steps_done_suggests_keep_working(tk):
    # ORCH-4241 (owner picked draft 3 of ORCH-4233, in place of ORCH-3271's note): all steps done, but a
    # Done-when part no task covers has no proof: its row says so and Keep working is the filled button
    root, tid = tk
    _in_review(root, tid)
    t = tickets.load(root, tid)
    t["done_when"] = "A part no task covers."
    card = review.check_card(t, root)
    assert card["suggest"] == "no" and card["left"]["tone"] == "warn"
    assert card["left"]["title"] == "1 part has no evidence yet"
    assert card["parts"] == [{"asked": "A part no task covers.", "state": "missing"}]


def test_check_card_parts_carry_what_came_and_the_proof(tk):
    """ORCH-4241: one row per Done-when part, its proof as chips; a guard part is never asked for."""
    root, tid = tk
    t = tickets.load(root, tid)
    t["done_when"] = "The page shows the switch; nothing else changes; pytest passes"
    t["checklist"] = [
        {"id": "c1", "text": "Build the switch", "done": True, "covers": "The page shows the switch",
         "evidence": [{"type": "pr", "ref": "https://github.com/o/r/pull/12", "summary": "switch row"}]},
        {"id": "c2", "text": "Run the tests", "done": True, "covers": "pytest passes",
         "evidence": [{"type": "command", "ref": "pytest", "exit": 1}]},
    ]  # fmt: skip
    parts = review.check_parts(t)
    assert [p["asked"] for p in parts] == ["The page shows the switch", "pytest passes"]
    assert parts[0]["state"] == "ok" and parts[0]["proof"] == [{"text": "Pull request #12", "tone": "info"}]
    assert "switch row" in parts[0]["got"]
    assert parts[1]["state"] == "fail"


def test_stack_and_needs_carry_the_helpers_reason_for_its_suggested_answer(tk):
    """ORCH-3400: `orch ask --because` reaches Review (stack) and Home (needs rows), so the card shows it
    under the suggested option; no suggested answer, no reason."""
    from orch import needs

    root, _ = tk
    text = "Send the newsletter now or wait for sales review?"
    a = tickets.create(root, "Newsletter", ME)["id"]
    why = "Sales has not seen the prices"
    tickets.ask(root, a, text, ["Wait for sales", "Send now"], "Wait for sales", "agent:claude", because=why)
    b = tickets.create(root, "No suggestion", ME)["id"]
    tickets.ask(root, b, "Which day?", ["Tuesday", "Thursday"], None, "agent:claude")
    rows = {i["ticket"]: i for i in review.stack(root)}
    assert rows[a]["because"] == "Sales has not seen the prices"
    assert "because" not in rows[b]
    home = {r["ticket"]: r for r in needs.core_rows(root) if r.get("answer")}
    assert home[a]["answer"]["because"] == "Sales has not seen the prices"
    assert "because" not in home[b]["answer"]


def _wont_q(root, tid, cid):
    _, q = tickets.ask(
        root,
        tid,
        f"Mark step {cid} as won't do?",
        ["yes", "No, run it in CI"],
        None,
        "agent:claude",
        check=cid,
    )
    return q


def test_yes_on_a_wont_do_question_marks_the_step(tk, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    proj, tid = tk
    tickets.check_add(proj, tid, "Run on iOS", "agent:claude")
    q = _wont_q(proj, tid, "c1")
    review.decide(proj, tid, q["id"], "ok", "yes", None, by=ME, via="test")
    step = tickets.load(proj, tid)["checklist"][0]
    assert step["wont_do"] is True and step["done"] is False


def test_no_on_a_wont_do_question_leaves_the_step_open(tk, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    proj, tid = tk
    tickets.check_add(proj, tid, "Run on iOS", "agent:claude")
    q = _wont_q(proj, tid, "c1")
    review.decide(proj, tid, q["id"], "ok", "No, run it in CI", None, by=ME, via="test")
    assert not tickets.load(proj, tid)["checklist"][0].get("wont_do")


def _wont_step(proj, tid, monkeypatch, tool=None):
    monkeypatch.setattr(tickets, "agent_tool", lambda: tool)
    tickets.check_add(proj, tid, "Run on iOS", "agent:claude")
    return _wont_q(proj, tid, "c1")["id"]


NO = "No, run it in CI"


@pytest.mark.parametrize("tool", [None, "claude"])  # claude: the dashboard was started from a helper
def test_a_yes_changed_to_no_opens_the_step_again(tk, monkeypatch, tool):
    """ORCH-5491: change() recorded the No and left the step won't do, so the helper never ran it."""
    proj, tid = tk
    qid = _wont_step(proj, tid, monkeypatch, tool)
    review.decide(proj, tid, qid, "ok", "yes", None, by=ME, via="dashboard")
    assert tickets.load(proj, tid)["checklist"][0]["wont_do"] is True
    new = review.change(proj, tid, qid, "ok", NO, None, by=ME, via="dashboard")
    t = tickets.load(proj, tid)
    step = t["checklist"][0]
    assert new["answer"] == NO
    assert not step.get("wont_do") and not step.get("reason") and step["done"] is False
    lines = [h["text"] for h in t["history"]]
    assert sum(x == "Reopened c1" for x in lines) == 1, lines
    assert not any("Could not" in x for x in lines), lines


def test_yes_no_yes_ends_as_wont_do_and_the_next_no_opens_it(tk, monkeypatch):
    proj, tid = tk
    q1 = _wont_step(proj, tid, monkeypatch)
    review.decide(proj, tid, q1, "ok", "yes", None, by=ME, via="dashboard")
    q2 = review.change(proj, tid, q1, "ok", NO, None, by=ME, via="dashboard")["id"]
    q3 = review.change(proj, tid, q2, "ok", "yes", None, by=ME, via="dashboard")["id"]
    t = tickets.load(proj, tid)
    assert t["checklist"][0]["wont_do"] is True
    assert sum("as won't do" in h["text"] for h in t["history"]) == 2  # q1 and q3, no double mark
    review.change(proj, tid, q3, "ok", NO, None, by=ME, via="dashboard")
    assert not tickets.load(proj, tid)["checklist"][0].get("wont_do")


def test_a_step_the_person_marked_with_their_own_reason_stays_wont_do(tk, monkeypatch):
    proj, tid = tk
    qid = _wont_step(proj, tid, monkeypatch)
    review.decide(proj, tid, qid, "ok", "yes", None, by=ME, via="dashboard")
    tickets.check_wont_do(proj, tid, "c1", ME, "No iPhone here")
    review.change(proj, tid, qid, "ok", NO, None, by=ME, via="dashboard")
    t = tickets.load(proj, tid)
    step = t["checklist"][0]
    assert step["wont_do"] is True and step["reason"] == "No iPhone here"
    assert not any("Reopened" in h["text"] or "Could not" in h["text"] for h in t["history"])


def test_a_step_the_person_marked_before_answering_closes_its_question(tk, monkeypatch):
    """The step is finished, so its question is taken back (ORCH-4722): no yes or No can move the step."""
    proj, tid = tk
    qid = _wont_step(proj, tid, monkeypatch)
    tickets.check_wont_do(proj, tid, "c1", ME, "No iPhone here")
    with pytest.raises(Refused, match="taken back"):
        review.decide(proj, tid, qid, "ok", "yes", None, by=ME, via="dashboard")
    with pytest.raises(Refused, match="taken back"):
        review.change(proj, tid, qid, "ok", NO, None, by=ME, via="dashboard")
    step = tickets.load(proj, tid)["checklist"][0]
    assert step["wont_do"] is True and step["reason"] == "No iPhone here"


def test_a_changed_yes_a_helper_wrote_in_the_terminal_says_why_the_step_stays(tk, monkeypatch):
    """Only a person opens a won't-do step. A change that is not a person's click leaves it and says so."""
    proj, tid = tk
    qid = _wont_step(proj, tid, monkeypatch)
    review.decide(proj, tid, qid, "ok", "yes", None, by=ME, via="dashboard")
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    review.change(proj, tid, qid, "ok", NO, None, by=ME, via="cli")
    t = tickets.load(proj, tid)
    assert t["checklist"][0]["wont_do"] is True
    assert sum("Could not open c1 again" in h["text"] for h in t["history"]) == 1


def test_a_yes_marks_the_step_once_even_when_the_server_runs_under_a_helper(tk, monkeypatch):
    """ORCH-3942: tickets.answer marks the step on a person's click; decide then marked it a second time, or,
    when the dashboard ran under a helper, wrote a false 'Could not mark c1' line. Now one mark, no alarm."""
    proj, tid = tk
    tickets.check_add(proj, tid, "Run on iOS", "agent:claude")
    q = _wont_q(proj, tid, "c1")
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")  # the server was started from a helper
    review.decide(proj, tid, q["id"], "ok", "yes", None, by=ME, via="dashboard")
    t = tickets.load(proj, tid)
    assert t["checklist"][0]["wont_do"] is True
    lines = [h["text"] for h in t["history"]]
    assert sum("as won't do" in x for x in lines) == 1, lines
