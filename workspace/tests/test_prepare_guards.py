"""ORCH-741: the guards that keep Prepare cheap and calm (accepted draft ORCH-730, section 4).

- a program check skips Prepare with no AI call when every field is filled (sub-tickets, Factory, automation);
- one Prepare per ticket, also for tickets from the phone, Chat, the relay and automation;
- a daily limit per workspace, shown in Usage;
- a person's later edit wins and an old Prepare result never changes a newer status;
- a Settings switch, on by default.
"""

import json
import os
import time

import pytest
from test_usage import SID, SID2
from test_usage import line as usage_line
from test_usage import write as usage_write

from orch import config, prepare, runs, runs_live, tickets
from orch.errors import Refused
from orch.runs import Busy
from orch.runs_live import resume_after_answer as _real_resume  # the real one (conftest stubs it per test)


@pytest.fixture
def starts(monkeypatch):
    """No helper is spawned: the inner prepare start is recorded instead (an AI call would happen there)."""
    calls: list[str] = []

    def fake_start(root, tid, by, **kw):
        if kw.get("prepare") and not kw.get("_prepare"):  # the CLI's way in
            return runs.start_prepare(root, tid, by, agent=kw.get("agent"))
        assert kw.get("_prepare") is True
        calls.append(tid)
        return {"ticket": tid, "run": f"r_{len(calls)}", "agent": "fake", "log": "x", "mode": "oneshot"}

    monkeypatch.setattr(runs, "start", fake_start)
    monkeypatch.setattr(runs_live, "_full", lambda root: 0)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)
    return calls


def _complete(proj, tid, by="agent:claude"):
    tickets.tidy(
        proj, tid, "Monthly sales report", by, fields={"done_when": "The report is in the shared folder"},
        description="Make the monthly sales report for the team.", estimate={"minutes": 30, "cost": 2},
    )  # fmt: skip


def _history(proj, tid):
    return [h["text"] for h in tickets.load(proj, tid)["history"]]


# ---------------------------------------------------------------- skip when complete, no AI call


def test_a_ticket_with_every_field_filled_is_not_prepared_and_nothing_changes(proj, new_ticket, starts):
    tid = new_ticket("Monthly sales report")
    _complete(proj, tid)
    before = tickets.load(proj, tid)
    r = runs.start_prepare(proj, tid, "human:t")
    assert r["skipped"] == "every field is filled already"
    assert starts == []  # no helper, no AI call
    after = tickets.load(proj, tid)
    assert "prepare" not in after and after["history"] == before["history"]
    assert prepare.used(proj)["used"] == 0  # a skip does not count against the daily limit


@pytest.mark.parametrize("missing", ["description", "done_when", "estimate"])
def test_one_missing_field_still_prepares(proj, new_ticket, starts, missing):
    tid = new_ticket("Monthly sales report")
    _complete(proj, tid)
    tickets.apply_op(proj, tid, lambda t: t.pop(missing), by=tickets.SYSTEM)
    assert prepare.skip_reason(proj, tickets.load(proj, tid)) is None
    assert "skipped" not in runs.start_prepare(proj, tid, "human:t") and starts == [tid]


def test_a_placeholder_title_still_prepares_even_with_every_other_field(proj, starts):
    t = tickets.create_from_input(
        proj, "please make the sales report\nwith the numbers from october", "human:t"
    )
    tickets.apply_op(
        proj, t["id"],
        lambda x: x.update(description="d", done_when="w", estimate={"minutes": 5, "cost": 1}),
        by=tickets.SYSTEM,
    )  # fmt: skip
    assert tickets.load(proj, t["id"]).get("title_auto") is True
    assert prepare.skip_reason(proj, tickets.load(proj, t["id"])) is None


def test_an_agent_ticket_with_every_field_skips_factory_and_automation_alike(proj, starts):
    for by in ("agent:factory", "agent:automation", "agent:claude"):
        t = tickets.create(proj, "Collect the numbers", by)
        _complete(proj, t["id"], by)
        assert runs.start_prepare(proj, t["id"], "human:t")["skipped"] == "every field is filled already"
    assert starts == []


def test_a_sub_ticket_a_helper_made_is_never_prepared_again_but_a_persons_is(proj, new_ticket, starts):
    parent = new_ticket("Big report")
    sub = tickets.create(proj, "Part one", "agent:claude", parent=parent)  # e.g. a split Prepare suggested
    assert runs.start_prepare(proj, sub["id"], "human:t")["skipped"] == "a helper made this sub-ticket"
    mine = tickets.create(proj, "Part two", "human:t", parent=parent)
    assert "skipped" not in runs.start_prepare(proj, mine["id"], "human:t")
    assert starts == [mine["id"]]


def test_an_epic_the_person_split_into_tickets_is_not_prepared(proj, starts):
    epic = tickets.create(proj, "Autumn fair: everything for our stand", "human:t", epic=True)
    assert runs.start_prepare(proj, epic["id"], "human:t")["skipped"] == "it is an epic with its tickets"
    assert starts == [] and "prepare" not in tickets.load(proj, epic["id"])


# ---------------------------------------------------------------- once per ticket


def test_a_prepared_ticket_is_never_prepared_a_second_time(proj, new_ticket, starts):
    tid = new_ticket("sales report pls")
    assert "skipped" not in runs.start_prepare(proj, tid, "human:t")
    tickets.set_prepare(proj, tid, "prepared", "agent:fake", run="r_1")
    r = runs.start_prepare(proj, tid, "human:t")  # a second Save, or a repeated delivery
    assert r["skipped"] == "it was prepared already" and starts == [tid]


def test_a_crashed_prepare_may_try_again_once_more(proj, new_ticket, starts):
    tid = new_ticket("sales report pls")
    tickets.set_prepare(proj, tid, "not_prepared", "orch", why="the helper stopped with an error")
    assert "skipped" not in runs.start_prepare(proj, tid, "human:t") and starts == [tid]


def test_a_prepare_already_running_is_not_started_twice(proj, new_ticket, starts):
    tid = new_ticket("sales report pls")
    runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    with pytest.raises(Refused, match="already works"):
        runs.start_prepare(proj, tid, "human:t")
    assert starts == []


@pytest.mark.parametrize("origin", ["phone", "chat", "relay", "automation"])
def test_tickets_from_phone_chat_relay_and_automation_are_prepared_once(proj, starts, origin):
    by = {"phone": "relay:ph_abc", "chat": "human:t", "relay": "relay:ws_x", "automation": "agent:automation"}
    t = tickets.create_from_input(proj, "the email from Anna about the october numbers", by[origin])
    tickets.ext_set(proj, t["id"], "relay", json.dumps({"origin": origin, "message": "m_1"}), by[origin])
    assert "skipped" not in runs.start_prepare(proj, t["id"], by[origin])
    tickets.set_prepare(proj, t["id"], "prepared", "agent:fake", run="r_1")
    for _ in range(3):  # the same message delivered again
        assert runs.start_prepare(proj, t["id"], by[origin])["skipped"] == "it was prepared already"
    assert starts == [t["id"]]


def test_a_skipped_prepare_gives_up_its_place_in_line(proj, new_ticket, starts):
    tid = new_ticket("sales report pls")
    tickets.set_prepare(proj, tid, "prepared", "agent:fake", run="r_1")
    runs_live._queue_for_slot(proj, tid, "human:t", "saved", "low", prepare=True)
    assert tid in [t for t, _ in runs_live.waiting_line(proj)]
    assert runs_live.start_waiting(proj) == []
    assert tid not in [t for t, _ in runs_live.waiting_line(proj)]  # not tried again on every pass
    assert starts == []


def test_a_persons_queued_start_keeps_its_place_when_prepare_is_skipped(proj, new_ticket):
    tid = new_ticket("sales report pls")
    runs_live._queue_for_slot(proj, tid, "human:t", "start", "normal")
    runs._drop_prepare_slot(proj, tid)
    assert tid in [t for t, _ in runs_live.waiting_line(proj)]


# ---------------------------------------------------------------- daily limit per workspace


def test_the_daily_limit_stops_prepare_and_the_ticket_stays_as_saved(proj, new_ticket, starts, run):
    code, _, err = run("config", "set", "workflow.prepare_daily_limit", "2", "--by", "human:t")
    assert code == 0, err
    a, b, c = (new_ticket(f"report {i} pls") for i in range(3))
    assert "skipped" not in runs.start_prepare(proj, a, "human:t")
    assert "skipped" not in runs.start_prepare(proj, b, "human:t")
    r = runs.start_prepare(proj, c, "human:t")
    assert r["skipped"] == prepare.LIMIT_WHY and starts == [a, b]
    t = tickets.load(proj, c)
    assert t["status"] == "open" and t["prepare"]["state"] == "not_prepared"
    assert any(x.startswith("Not prepared yet: today's limit") for x in _history(proj, c))
    assert prepare.used(proj) == {"used": 2, "limit": 2}


def test_the_limit_counts_24_hours_back(proj):
    config.set_key(proj, "workflow", "prepare_daily_limit", 1)
    now = time.time()
    assert prepare.take(proj, now - 25 * 3600)
    assert prepare.take(proj, now)  # the old one fell out of the window
    assert not prepare.take(proj, now + 60)
    assert prepare.used(proj, now + 60)["used"] == 1


def test_a_start_that_waits_or_fails_gives_its_count_back(proj, new_ticket, monkeypatch):
    monkeypatch.setattr(runs_live, "_full", lambda root: 0)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)

    def busy(*a, **k):
        raise Busy("someone else claimed it", {})

    monkeypatch.setattr(runs, "start", busy)
    with pytest.raises(Busy):
        runs.start_prepare(proj, new_ticket("x pls"), "human:t")

    def boom(*a, **k):
        raise Refused("no helper")

    monkeypatch.setattr(runs, "start", boom)
    with pytest.raises(Refused):
        runs.start_prepare(proj, new_ticket("y pls"), "human:t")
    assert prepare.used(proj)["used"] == 0


def test_limit_zero_prepares_nothing_and_start_still_works(proj, new_ticket, starts):
    config.set_key(proj, "workflow", "prepare_daily_limit", 0)
    tid = new_ticket("x pls")
    assert runs.start_prepare(proj, tid, "human:t")["skipped"] == prepare.LIMIT_WHY and starts == []
    assert tickets.load(proj, tid)["status"] == "open" and not tickets.load(proj, tid).get("started")


def test_only_a_person_raises_the_daily_limit(proj, run):
    assert config.prepare_daily_limit(proj) == config.DEFAULT_PREPARE_DAILY_LIMIT == 30
    code, _, err = run("config", "set", "workflow.prepare_daily_limit", "50", "--by", "agent:claude")
    assert code == 2 and "Only a person" in err
    code, _, err = run("config", "set", "workflow.prepare_daily_limit", "10", "--by", "agent:claude")
    assert code == 0, err  # lowering spends less: anyone
    code, _, _ = run("config", "set", "workflow.prepare_daily_limit", "50", "--by", "human:t")
    assert code == 0 and config.prepare_daily_limit(proj) == 50
    code, _, err = run("config", "set", "workflow.prepare_daily_limit", "lots", "--by", "human:t")
    assert code == 2 and "whole number" in err
    code, out, _ = run("config", "get", "workflow.prepare_daily_limit")
    assert code == 0 and "50" in out


# ---------------------------------------------------------------- a person's later edit wins


def test_fields_a_person_wrote_while_prepare_ran_are_kept(proj, new_ticket, run):
    tid = new_ticket("sales report pls")
    code, _, err = run(
        "ticket", "edit", tid, "--title", "November sales report", "--done-when", "Anna has the report",
        "--by", "human:t",
    )  # fmt: skip
    assert code == 0, err
    # the prepare helper's result, written against the version it read
    tickets.tidy(
        proj, tid, "Monthly sales report", "agent:fake", fields={"done_when": "The report is in the folder"},
        description="Make the report.", estimate={"minutes": 30, "cost": 2},
    )  # fmt: skip
    t = tickets.load(proj, tid)
    assert t["title"] == "November sales report" and t["done_when"] == "Anna has the report"
    assert t["description"] == "Make the report." and t["estimate"]["minutes"] == 30  # empty ones are filled


def test_a_persons_edit_right_after_save_is_not_refused_by_prepare_starting(proj, new_ticket):
    # the page holds the revision of the saved ticket; Prepare starting in the background must not make the
    # person's first edit a conflict (dashboard click-through a-ticket-properties, ORCH-741)
    tid = new_ticket("sales report pls")
    seen = tickets.revision(tickets.load(proj, tid))
    tickets.set_prepare(proj, tid, "waiting", "orch")
    tickets.set_prepare(proj, tid, "preparing", "human:t", run="r_1", line="Claude is preparing the ticket")
    assert tickets.load(proj, tid)["prepare"]["state"] == "preparing"
    tickets.edit(proj, tid, "November sales report", "human:t", if_revision=seen)
    assert tickets.load(proj, tid)["title"] == "November sales report"


@pytest.mark.parametrize("status", ["active", "ready", "dropped", "done"])
def test_an_old_prepare_result_never_changes_a_newer_status(proj, new_ticket, status):
    tid = new_ticket("sales report pls")
    tickets.set_prepare(proj, tid, "preparing", "orch", run="r_1")
    tickets.set_status(proj, tid, status, "human:t", person=True)
    for state in ("prepared", "not_prepared"):
        assert tickets.set_prepare(proj, tid, state, "agent:fake", run="r_1") is False
    assert tickets.load(proj, tid)["status"] == status


def test_the_prepare_helper_cannot_change_the_status(proj, new_ticket, monkeypatch):
    tid = new_ticket("sales report pls")
    runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    assert prepare.running_prepare(proj, tid)
    for status in ("active", "done", "dropped"):
        with pytest.raises(Refused, match="being prepared"):
            tickets.set_status(proj, tid, status, "agent:claude")
    monkeypatch.setenv("CLAUDECODE", "1")  # an agent in the environment, whatever --by says
    with pytest.raises(Refused, match="being prepared"):
        tickets.set_status(proj, tid, "active", "human:t")
    monkeypatch.delenv("CLAUDECODE")
    tickets.set_status(proj, tid, "active", "human:t")  # a person still moves it
    assert tickets.load(proj, tid)["status"] == "active"


def test_a_helper_on_a_normal_run_still_changes_the_status(proj, new_ticket):
    tid = new_ticket("sales report pls")
    runs.claim(proj, tid, "human:t", "fake", pid=os.getpid())
    assert not prepare.running_prepare(proj, tid)
    tickets.set_status(proj, tid, "ready", "agent:claude")
    assert tickets.load(proj, tid)["status"] == "ready"


# ---------------------------------------------------------------- the Settings switch


def test_prepare_on_save_is_on_by_default(proj):
    assert config.prepare_on_save_on(proj) is True


def test_switched_off_nothing_is_prepared_and_the_ticket_is_untouched(proj, new_ticket, starts, run):
    code, _, err = run("config", "set", "workflow.prepare_on_save", "off", "--by", "agent:claude")
    assert code == 0, err  # turning it off spends less: anyone
    tid = new_ticket("sales report pls")
    before = tickets.load(proj, tid)
    assert runs.start_prepare(proj, tid, "human:t")["skipped"] == "Prepare on Save is off in Settings"
    assert starts == [] and tickets.load(proj, tid) == before
    code, out, _ = run("run", "start", tid, "--prepare", "--by", "human:t")
    assert code == 0 and "Not prepared: Prepare on Save is off" in out


def test_only_a_person_turns_prepare_on_save_on(proj, run):
    config.set_prepare_on_save(proj, False)
    code, _, err = run("config", "set", "workflow.prepare_on_save", "on", "--by", "agent:claude")
    assert code == 2 and "Only a person" in err and config.prepare_on_save_on(proj) is False
    code, _, err = run("config", "set", "workflow.prepare_on_save", "on", "--by", "human:t")
    assert code == 0, err
    code, out, _ = run("config", "get", "workflow.prepare_on_save")
    assert code == 0 and "true" in out.lower()


def test_with_the_limit_reached_a_busy_machine_does_not_queue_it_for_later(proj, new_ticket, monkeypatch):
    config.set_key(proj, "workflow", "prepare_daily_limit", 0)
    monkeypatch.setattr(runs_live, "_full", lambda root: 3)  # every helper place taken
    tid = new_ticket("x pls")
    assert runs.start_prepare(proj, tid, "human:t")["skipped"] == prepare.LIMIT_WHY
    assert tid not in [t for t, _ in runs_live.waiting_line(proj)]
    assert tickets.load(proj, tid)["prepare"]["state"] == "not_prepared"


def test_a_prepare_that_waited_in_line_and_is_then_skipped_does_not_stay_waiting(proj, new_ticket, starts):
    tid = new_ticket("x pls")
    tickets.set_prepare(proj, tid, "waiting", "human:t")
    runs_live._queue_for_slot(proj, tid, "human:t", "saved", "low", prepare=True)
    config.set_prepare_on_save(proj, False)  # turned off while it waited
    assert runs_live.start_waiting(proj) == [] and starts == []
    p = tickets.load(proj, tid)["prepare"]
    assert p["state"] == "not_prepared" and "off in Settings" in p["why"]


def test_every_status_path_is_closed_to_the_prepare_helper(proj, new_ticket):
    """set_status, a patch and a wait all go through the same guard (security review of ORCH-741)."""
    tid = new_ticket("sales report pls")
    runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    rev = tickets.load(proj, tid).get("revision", 0)
    with pytest.raises(Refused, match="being prepared"):
        tickets.patch(proj, tid, rev, json.dumps({"status": "done"}), "agent:claude")
    with pytest.raises(Refused, match="being prepared"):
        tickets.wait(proj, tid, "2099-01-01T10:00", None, "agent:claude")
    tickets.patch(proj, tid, rev, json.dumps({"owner": "Anna"}), "agent:claude")  # fields are fine
    assert tickets.load(proj, tid)["status"] == "open"


def test_preparing_one_question_keeps_the_ticket_in_backlog(proj, new_ticket):
    tid = new_ticket("the report Anna asked for")
    runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    tickets.ask(proj, tid, "Which month?", ["October", "November"], "November", "agent:claude")
    t = tickets.load(proj, tid)
    assert t["status"] == "open" and not t.get("waiting_on") and len(t["questions"]) == 1
    other = new_ticket("normal ticket")  # outside Prepare a question still means Waiting
    tickets.ask(proj, other, "Which month?", ["October", "November"], "November", "agent:claude")
    assert tickets.load(proj, other)["status"] == "waiting"


# ---- ORCH-3411: what one preparation costs (owner 8 Dec: keep On, show it by the switch and on New ticket)


def test_a_new_workspace_shows_the_fair_guess(proj):
    assert prepare.cost(proj) == {"dollars": prepare.COST_GUESS, "measured": False, "n": 0}
    assert prepare.cost_words(proj) == "about $0.50"


def test_three_finished_preparations_give_their_middle_cost(proj):
    for d in (0.2, 0.9):
        prepare.record_cost(proj, d)
    assert prepare.cost(proj)["measured"] is False  # two are not enough yet
    prepare.record_cost(proj, 0.31)
    assert prepare.cost(proj) == {"dollars": 0.31, "measured": True, "n": 3}
    assert prepare.cost_words(proj) == "about $0.31"


def test_an_unknown_or_zero_cost_is_not_kept_and_only_the_last_ones_count(proj):
    for bad in (None, 0, -1, True, "0.4"):
        prepare.record_cost(proj, bad)
    assert prepare.cost(proj)["n"] == 0
    for _ in range(prepare.COST_KEEP):
        prepare.record_cost(proj, 5.0)
    for _ in range(prepare.COST_KEEP):
        prepare.record_cost(proj, 0.4)
    assert prepare.cost(proj) == {"dollars": 0.4, "measured": True, "n": prepare.COST_KEEP}


def test_a_prepare_run_that_ends_prepared_records_what_it_cost(proj, new_ticket, monkeypatch):
    from orch import usage

    tid = new_ticket()
    _complete(proj, tid)
    tickets.set_prepare(proj, tid, "preparing", "orch", run="r_1")
    monkeypatch.setattr(usage, "spend", lambda root, items: {items[0]["id"]: {"cost": 0.42, "seconds": 90}})
    runs._prepare_end(proj, tid, "r_1", 0, "agent:fake")
    assert tickets.load(proj, tid)["prepare"]["state"] == "prepared"
    assert prepare._costs(proj) == [0.42]
    runs._prepare_end(proj, tid, "r_1", 1, "agent:fake")  # an error records nothing
    assert prepare._costs(proj) == [0.42]


def _prepares(proj, tid, run, transcript, sid, *lines):
    """One prepare run as the wrapper does it: what the ticket cost before, the helper's turn, the end."""
    spent = runs._prepare_spent(proj, tid)
    usage_write(transcript, *lines)
    raw = tickets.load(proj, tid)
    if sid not in [s["id"] for s in raw.get("sessions") or []]:
        raw["sessions"] = [*(raw.get("sessions") or []), {"agent": "claude", "id": sid}]
        tickets._write(proj, raw)
    tickets.set_prepare(proj, tid, "preparing", "orch", run=run)
    runs._prepare_end(proj, tid, run, 0, "agent:fake", spent)


@pytest.mark.parametrize("same", [False, True], ids=["a new conversation", "the same conversation goes on"])
def test_a_second_preparation_of_a_ticket_records_its_own_cost_only(proj, new_ticket, monkeypatch, same):
    """ORCH-5520: prepared again (after a failed run, after an answer to its question) the run was kept with
    the earlier ones added, 0.42 then 0.84, read by the real usage reader from saved conversations."""
    cfg = proj.parent / f"{proj.name}_cfg"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    tid = new_ticket()
    _complete(proj, tid)
    first = usage_line("claude-opus-5-5", "m1", 100000, 1000)
    second = usage_line("claude-opus-5-5", "m2", 100000, 1000)
    _prepares(proj, tid, "r_1", cfg / "projects" / "-p" / f"{SID}.jsonl", SID, first)
    if same:
        _prepares(proj, tid, "r_2", cfg / "projects" / "-p" / f"{SID}.jsonl", SID, first, second)
    else:
        _prepares(proj, tid, "r_2", cfg / "projects" / "-p" / f"{SID2}.jsonl", SID2, second)
    a, b = prepare._costs(proj)
    assert a > 0 and a == pytest.approx(b, abs=0.001)


# ---------------------------------------------------------------- ORCH-4155: an answer to Prepare's question


@pytest.fixture
def real_resume(monkeypatch):
    """The real answer → start path (conftest stubs it); runs.start stays recorded by `starts`."""
    monkeypatch.setattr(runs_live, "resume_after_answer", _real_resume)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)  # the answer is the person's (the dashboard)


def _prepare_asks(proj, run, tid):
    rec = runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    code, _, err = run("ask", tid, "Formal tone?", "--option", "yes", "--option", "no", "--by", "agent:fake")
    assert code == 0, err
    runs.release(proj, tid, rec["run"])  # the one-step prepare run ends after asking
    t = tickets.load(proj, tid)
    assert t["status"] == "open" and any(h["text"] == "Asked q1" for h in t["history"])


def test_an_answer_to_prepares_question_lets_prepare_go_on(proj, run, new_ticket, starts, real_resume):
    """e2e r12 A11: the preparing run asked "Asked q1" (no ", waiting"), the answer woke no helper."""
    tid = new_ticket("welcome note pls")
    _prepare_asks(proj, run, tid)
    code, _, err = run("answer", tid, "q1", "yes", "--via", "dashboard", "--by", "human:t")
    assert code == 0, err
    assert starts == [tid]  # the prepare run again (the fixture asserts _prepare): no manual start
    assert tickets.load(proj, tid)["status"] == "open"  # still Backlog: only a person starts the work


def test_an_answer_wakes_prepare_also_when_it_filled_the_ticket_before_asking(
    proj, run, new_ticket, starts, real_resume
):
    """A real helper tidies first, then asks: its run ends Prepared (review of ORCH-4155)."""
    tid = new_ticket("welcome note pls")
    rec = runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    _complete(proj, tid)
    assert run("ask", tid, "Formal tone?", "--option", "yes", "--option", "no", "--by", "agent:fake")[0] == 0
    runs.release(proj, tid, rec["run"])
    runs._prepare_end(proj, tid, rec["run"], 0, "agent:fake")
    assert tickets.load(proj, tid)["prepare"]["state"] == "prepared"
    assert runs.start_prepare(proj, tid, "human:t")["skipped"]  # a second Save is still not prepared again
    assert run("answer", tid, "q1", "yes", "--via", "dashboard", "--by", "human:t")[0] == 0
    assert starts == [tid]


def test_an_answer_to_prepares_question_on_a_busy_machine_goes_on_when_a_helper_is_free(
    proj, run, new_ticket, starts, real_resume, monkeypatch
):
    tid = new_ticket("welcome note pls")
    rec = runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    _complete(proj, tid)
    assert run("ask", tid, "Formal tone?", "--option", "yes", "--option", "no", "--by", "agent:fake")[0] == 0
    runs.release(proj, tid, rec["run"])
    runs._prepare_end(proj, tid, rec["run"], 0, "agent:fake")
    monkeypatch.setattr(runs_live, "_full", lambda root: 3)  # every helper place taken
    assert run("answer", tid, "q1", "yes", "--via", "dashboard", "--by", "human:t")[0] == 0
    assert starts == [] and tid in [t for t, _ in runs_live.waiting_line(proj)]
    monkeypatch.setattr(runs_live, "_full", lambda root: 0)
    assert runs_live.start_waiting(proj) == [tid] and starts == [tid]


def test_an_answer_to_prepares_question_after_a_person_started_it_starts_the_work(
    proj, run, new_ticket, monkeypatch, real_resume
):
    tid = new_ticket("welcome note pls")
    _prepare_asks(proj, run, tid)
    tickets.mark_working(proj, tid, "human:t", "Fake")  # the person pressed Start meanwhile
    work: list[dict] = []
    monkeypatch.setattr(
        runs, "start", lambda root, t, by, **kw: work.append({"tid": t, **kw}) or {"run": "r_w"}
    )
    code, _, err = run("answer", tid, "q1", "yes", "--via", "dashboard", "--by", "human:t")
    assert code == 0, err
    assert work == [{"tid": tid}]  # a normal start, not a prepare run


def test_the_needs_list_dates_prepares_question_from_its_ask(proj, run, new_ticket):
    from orch import needs

    tid = new_ticket("welcome note pls")
    runs.claim(proj, tid, "human:t", "fake", pid=os.getpid(), prepare=True)
    assert run("ask", tid, "Formal tone?", "--option", "yes", "--option", "no", "--by", "agent:fake")[0] == 0
    t = tickets.load(proj, tid)
    at = next(h["at"] for h in t["history"] if h["text"] == "Asked q1")
    assert needs._asked_at(proj, t, "q1") == at
