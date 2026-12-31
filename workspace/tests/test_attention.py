"""Attention groups on Review (ORCH-2184, Focused review C): Quick look / Short decision / Take your time.
Plain rules on what orch knows; unknown risk is never a Quick look; groups never change what passes by
itself (the Reviewer and Away mode do not read them). Plus `orch ask --due` and the weekly measure."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import attention, autoreview, review, reviewer, tickets


def _item(kind, text="Move the old files to the archive folder?", **kw):
    return {"text": text, "card": kw.pop("card", {}), "card_kind": {"kind": kind}, **kw}


def test_rules_quick_only_with_a_clear_hint():
    g = attention.group_of
    assert g(_item("question", one_tap=True))["group"] == "quick"
    assert g(_item("document", proposal={"verdict": "accept", "why": "small"}))["group"] == "quick"
    passed = {"preview": {"type": "doc", "status": {"text": "All 12 tests passed", "tone": "done"}}}
    assert g(_item("check_result", text="", card=passed)) == {
        "group": "quick",
        "name": "Quick look",
        "why": "small and tested",
    }
    # no hint that it is small: a Short decision, never a guess
    assert g(_item("question"))["group"] == "short"
    assert g(_item("pictures", text=""))["group"] == "short"
    failed = {"preview": {"type": "doc", "status": {"text": "2 failed", "tone": "failed"}}}
    assert g(_item("check_result", text="", card=failed))["group"] == "short"
    assert g(_item("stuck", one_tap=True))["group"] == "short"


def test_unknown_risk_is_never_a_quick_look():
    g = attention.group_of
    # words orch cannot read plainly, a vague go-ahead, or a card too deep to read: not quick
    assert (
        g(_item("question", text="Alte Dateien ins Archiv verschieben, später?", one_tap=True))["group"]
        == "short"
    )
    assert g(_item("question", text="Ready to go ahead as planned?", one_tap=True))["group"] == "short"
    deep: dict = {"a": "x"}
    for _ in range(8):
        deep = {"a": deep}
    assert g(_item("question", card={"preview": deep}, one_tap=True))["group"] == "short"
    assert g({})["group"] == "short"
    assert g(None)["group"] == "short"


def test_take_your_time_for_live_risky_or_long():
    g = attention.group_of
    assert g(_item("put_live", text="Merge it"))["why"] == "it puts something live"
    assert g(_item("try_yourself"))["group"] == "time"
    risky = g(_item("question", text="Buy the 50 seat plan for 400 EUR?", one_tap=True))
    assert risky["group"] == "time" and risky["why"] == "costs money"
    # the Reviewer's accept does not make a risky card quick
    assert (
        g(_item("document", text="Delete the old table", proposal={"verdict": "accept"}))["group"] == "time"
    )
    long_doc = {"preview": {"type": "doc", "paras": ["line " * 301]}}
    assert g(_item("document", text="", card=long_doc))["why"] == "long to read"
    short_doc = {"preview": {"type": "doc", "paras": ["line " * 40]}}
    assert g(_item("document", text="", card=short_doc))["group"] == "short"


def test_review_list_carries_the_group_and_filters_by_it(proj, run, new_ticket):
    quick = new_ticket("Files")
    risky = new_ticket("Plan")
    assert (
        run(
            "ask",
            quick,
            "Move the old files to the archive folder?",
            "--option",
            "Move",
            "--option",
            "Leave",
            "--recommend",
            "Move",
            "--by",
            "agent:helper",
        )[0]
        == 0
    )
    assert (
        run(
            "ask",
            risky,
            "Buy the bigger plan for the team?",
            "--option",
            "Buy",
            "--option",
            "Wait",
            "--recommend",
            "Buy",
            "--by",
            "agent:helper",
        )[0]
        == 0
    )
    groups = {c["ticket"]: c["attention"] for c in review.stack(proj)}
    assert groups[risky]["group"] == "time"
    assert groups[quick]["group"] in ("quick", "short")
    code, out, err = run("review", "list", "--group", "time", "--json")
    assert code == 0, out + err
    cards = json.loads(out)["cards"]
    assert [c["ticket"] for c in cards] == [risky]
    code, out, _ = run("review", "list", "--group", "time")
    assert "1 thing waits on you in Take your time." in out


def test_review_list_names_the_set_beside_its_cards(run, new_ticket):
    """ORCH-5058: cards asked with one `--group` name say it; a card alone in its set does not."""
    for title, name in (("Four groups", "Settings"), ("One name", " settings "), ("Header", "Home look")):
        args = ("--draft", title, "--then", "I ship it.", "--group", name, "--by", "agent:helper")
        code, out, err = run("ask", new_ticket(title), "Is this right?", *args)
        assert code == 0, out + err
    code, out, err = run("review", "list")
    assert code == 0, out + err
    line = {
        t: next(x for x in out.splitlines() if x.endswith(t) or f"{t}  (" in x)
        for t in ("Four groups", "One name", "Header")
    }
    assert "Four groups  (set: Settings)" in line["Four groups"]
    assert "One name  (set: settings)" in line["One name"]
    assert "set:" not in line["Header"]


def test_groups_never_change_what_passes_by_itself():
    # neither the Reviewer nor Away mode reads the groups: what passes by itself stays their own setting
    src = Path(attention.__file__).parent
    for mod in (reviewer, autoreview):
        assert "attention" not in Path(mod.__file__).read_text(encoding="utf-8")
    assert "tickets.apply_op" not in (src / "attention.py").read_text(encoding="utf-8")


def test_due_is_kept_in_utc_shown_and_in_the_digest(proj, run, new_ticket):
    tid = new_ticket("Files")
    code, out, err = run(
        "ask",
        tid,
        "Keep the old file name?",
        "--option",
        "Keep",
        "--option",
        "Rename",
        "--recommend",
        "Keep",
        "--due",
        "2026-12-01T09:00:00+01:00",
        "--by",
        "agent:helper",
    )
    assert code == 0, out + err
    q = tickets.load(proj, tid)["questions"][0]
    assert q["due"] == "2026-12-01T08:00:00Z"
    assert tickets.question_digest(q) != tickets.question_digest({k: v for k, v in q.items() if k != "due"})
    assert review.stack(proj)[0]["due"] == "2026-12-01T08:00:00Z"
    code, out, err = run(
        "ask",
        tid,
        "Another one?",
        "--option",
        "A",
        "--option",
        "B",
        "--recommend",
        "A",
        "--due",
        "Friday",
        "--by",
        "agent:helper",
    )
    assert code == 2 and "is not a time" in out + err


def _put(proj, tid, fn):
    tickets.apply_op(proj, tid, fn, by="human:owner")


def test_week_counts_undos_send_backs_and_missed_deadlines(proj, run, new_ticket):
    now = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    tid = new_ticket("Files")

    def op(t):
        t["history"] += [
            {"at": iso(now - timedelta(days=1)), "by": "human:owner", "text": autoreview.UNDONE_LINE + "x"},
            {"at": iso(now - timedelta(days=9)), "by": "human:owner", "text": autoreview.UNDONE_LINE + "old"},
            {"at": iso(now - timedelta(days=2)), "by": "human:owner", "text": "Status done -> open"},
            {"at": iso(now - timedelta(days=2)), "by": "human:owner", "text": "Status review -> done"},
        ]
        base = {"options": ["A", "B"], "recommended": None, "answered_by": None, "via": None}
        t["questions"] += [
            {**base, "id": "q1", "text": "a", "answer": None, "due": iso(now - timedelta(days=1))},
            {
                **base,
                "id": "q2",
                "text": "b",
                "answer": "A",
                "at": iso(now - timedelta(days=3)),
                "due": iso(now - timedelta(days=2)),
            },
            {
                **base,
                "id": "q3",
                "text": "c",
                "answer": "A",
                "at": iso(now - timedelta(days=1)),
                "due": iso(now - timedelta(days=2)),
            },
            {**base, "id": "q4", "text": "d", "answer": None, "due": iso(now + timedelta(days=1))},
        ]

    _put(proj, tid, op)
    w = attention.week(proj, now=now)
    assert (w["undos"], w["sent_back_later"], w["missed_deadlines"]) == (1, 1, 2)
    code, out, err = run("review", "list", "--week")
    assert code == 0, out + err
    assert "Last 7 days:" in out and "Next:" in out


# ---------------------------------------------------------------- ORCH-5059: what really waits


def test_what_waits_is_read_from_facts_not_from_the_card_kind():
    ask = {"card_kind": {"kind": "question", "lane": "holds_up"}}
    open_step = {"checklist": [{"id": "c1", "text": "Build it", "done": False}]}
    all_done = {"checklist": [{"id": "c1", "text": "Build it", "done": True}]}
    assert attention.waits_of(ask, {"checklist": []})["group"] == "can_wait"  # a proposal nothing waits on
    assert attention.waits_of(ask, all_done) == {"group": "can_wait", "name": "Can wait", "holds": ""}
    assert attention.waits_of(ask, open_step) == {
        "group": "work",
        "name": "Work waits",
        "holds": "holds a task",
    }
    pr = {"kind": "github-pr", "url": "https://github.com/a/b/pull/59", "status": "open"}
    assert attention.waits_of(ask, {**open_step, "refs": [pr]})["holds"] == "holds #59"
    merged = {**pr, "status": "merged"}
    assert attention.waits_of(ask, {**open_step, "refs": [merged]})["holds"] == "holds a task"
    assert attention.waits_of(ask, all_done, ["DEM-4"])["holds"] == "holds DEM-4"
    assert attention.waits_of(ask, all_done, ["DEM-4", "DEM-5"])["holds"] == "holds 2 tickets"
    # orch's own hold, work that stopped and a release are work; a new request starts nothing yet
    keeper = {**ask, "asked_by": "agent:release-keeper"}
    assert attention.waits_of(keeper, all_done)["holds"] == "holds a release"
    assert attention.waits_of({"card_kind": {"kind": "put_live", "lane": "click"}})["group"] == "work"
    assert attention.waits_of({"card_kind": {"kind": "stuck", "lane": "holds_up"}})["holds"] == "work stopped"
    assert attention.waits_of({**ask, "new_request": True}, open_step)["group"] == "can_wait"
    # ORCH-6418: but another workspace that asked waits for the answer; a phone's own request does not
    theirs = {"ext": {"relay": {"from": "ws_reports001", "from_name": "Reports"}}}
    request = {**ask, "new_request": True}
    assert attention.waits_of(request, theirs)["group"] == "work"
    assert attention.waits_of(request, theirs)["holds"] == "Reports waits"
    del theirs["ext"]["relay"]["from_name"]
    assert attention.waits_of(request, theirs)["holds"] == "another workspace waits"
    assert attention.waits_of(request, {"ext": {"relay": {"from": "ph_x"}}})["group"] == "can_wait"
    # a result to look at is its own group, also with an open step
    for lane in ("look", "proposed"):
        assert attention.waits_of({"card_kind": {"kind": "document", "lane": lane}}, open_step) == {
            "group": "result",
            "name": "Look at the result",
            "holds": "",
        }
    assert attention.waits_of(None)["group"] == "can_wait"  # nothing known: never claims that work waits


def test_waited_on_names_the_open_tickets_that_wait_by_id_or_key():
    rows = [
        {"id": "t_a", "key": "DEM-1", "status": "waiting"},
        {"id": "t_b", "key": "DEM-2", "status": "waiting", "waiting_on": {"kind": "ticket", "ref": "dem-1"}},
        {"id": "t_c", "key": "DEM-3", "status": "waiting", "waiting_on": {"kind": "ticket", "ref": "t_a"}},
        {"id": "t_d", "key": "DEM-4", "status": "done", "waiting_on": {"kind": "ticket", "ref": "t_a"}},
        {"id": "t_e", "key": "DEM-5", "status": "waiting", "waiting_on": {"kind": "question", "ref": "q1"}},
        {"id": "t_f", "key": "DEM-6", "status": "waiting", "waiting_on": {"kind": "ticket", "ref": "t_f"}},
    ]
    assert attention.waited_on(rows) == {"t_a": ["DEM-2", "DEM-3"]}


def test_review_list_orders_by_what_waits(proj, run, new_ticket):
    """Work waits first, then results, then what can wait; the list says what a card holds."""

    def ask(tid, text):
        answers = ["--option", "Yes", "--option", "No", "--recommend", "Yes"]
        assert run("ask", tid, text, *answers, "--by", "agent:x")[0] == 0

    idle = new_ticket("Rename the settings groups")  # no step: nothing waits on its question
    ask(idle, "Use four groups?")
    busy = new_ticket("Move the files")
    assert run("check", "add", busy, "Move them", "--by", "agent:x")[0] == 0
    ask(busy, "Also move the old ones?")
    cards = review.stack(proj)
    assert [(c["ticket"], c["waits"]["group"]) for c in cards] == [(busy, "work"), (idle, "can_wait")]
    code, out, _ = run("review", "list")
    lines = out.splitlines()
    assert code == 0 and lines[1] == "Work waits" and lines[2].endswith("(holds a task)")
    assert lines[3] == "Can wait" and "Use four groups?" in lines[4]
    # a ticket that waits on the idle one makes its question hold work
    assert run("wait", busy, "--on", f"ticket:{idle}", "--by", "agent:x")[0] == 0
    waits = {c["ticket"]: c["waits"] for c in review.stack(proj)}
    assert waits[idle]["group"] == "work" and waits[idle]["holds"].startswith("holds ")


def test_every_wait_of_a_ticket_counts_and_a_wont_do_task_is_not_open():
    rows = [
        {
            "id": "t_a",
            "key": "DEM-1",
            "status": "waiting",
            "waiting_on": {"kind": "time", "ref": "2027-01-01"},
            "waits": [{"kind": "ticket", "ref": "DEM-2"}, {"kind": "time", "ref": "2027-01-01"}],
        },
        {"id": "t_b", "key": "DEM-2", "status": "active"},
    ]
    assert attention.waited_on(rows) == {"t_b": ["DEM-1"]}
    ask = {"card_kind": {"kind": "question", "lane": "holds_up"}}
    wont = {"checklist": [{"id": "c1", "done": True}, {"id": "c2", "done": False, "wont_do": True}]}
    assert attention.waits_of(ask, wont)["group"] == "can_wait"
