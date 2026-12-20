"""Start a ticket when another ticket is in Review or Done (ORCH-4060): setting the wait, and
`orch ticket new --start-when`."""

import json

from orch import prepare, tickets


def _status(proj, tid, status):
    tickets.apply_op(proj, tid, lambda t: t.update(status=status), by="agent:x")


def test_a_wait_on_a_ticket_stores_the_event_and_when_it_was_set(proj, run, new_ticket):
    other, tid = new_ticket("crew"), new_ticket("lead")
    code, out, _ = run("wait", tid, "--on", f"ticket:{other}", "--event", "done")
    assert code == 0
    w = tickets.load(proj, tid)["waiting_on"]
    assert w["kind"] == "ticket" and w["ref"] == other and w["on"] == "done" and w["at"]
    line = tickets.load(proj, tid)["history"][-1]["text"]
    assert "starts when it is Done" in line
    key = tickets.load(proj, other).get("key")
    if key:  # ORCH-4061: the line names the other ticket by its key (a page hides bare ids)
        assert f"Waiting on ticket {key}:" in line


def test_waiting_on_itself_is_refused(proj, run, new_ticket):
    tid = new_ticket("lead")
    code, _, err = run("wait", tid, "--on", f"ticket:{tid}")
    assert code == 2 and "cannot wait on itself" in err


def test_a_loop_is_refused_directly_and_through_another_ticket(proj, run, new_ticket):
    a, b, c = new_ticket("a"), new_ticket("b"), new_ticket("c")
    assert run("wait", b, "--on", f"ticket:{a}")[0] == 0
    code, _, err = run("wait", a, "--on", f"ticket:{b}")
    assert code == 2 and "already waits on this ticket" in err
    assert run("wait", c, "--on", f"ticket:{b}")[0] == 0  # c -> b -> a
    code, _, err = run("wait", a, "--on", f"ticket:{c}")
    assert code == 2 and "already waits on this ticket (through" in err
    assert tickets.load(proj, a)["status"] != "waiting"


def test_a_dropped_ticket_cannot_be_waited_on(proj, run, new_ticket):
    other, tid = new_ticket("crew"), new_ticket("lead")
    _status(proj, other, "dropped")
    code, _, err = run("wait", tid, "--on", f"ticket:{other}")
    assert code == 2 and "is dropped" in err


def test_a_ticket_already_in_review_gives_the_start_line_instead(proj, run, new_ticket):
    other, tid = new_ticket("crew"), new_ticket("lead")
    _status(proj, other, "review")
    code, _, err = run("wait", tid, "--on", f"ticket:{other}")
    assert code == 2 and "already in Review" in err and "orch run start" in err
    assert run("wait", tid, "--on", f"ticket:{other}", "--event", "done")[0] == 0  # Done is still to come


def test_event_goes_only_with_a_ticket_wait(proj, run, new_ticket):
    tid = new_ticket("lead")
    code, _, err = run("wait", tid, "--until", "2099-01-01T09:00", "--event", "done")
    assert code == 2 and "--event goes with --on ticket" in err


def test_an_old_wait_without_an_event_keeps_waking_on_any_finish():
    from orch import startwhen

    old = {"kind": "ticket", "ref": "X-1"}
    assert [s for s in ("active", "review", "done", "dropped") if startwhen.hit(s, old)] == [
        "review",
        "done",
        "dropped",
    ]
    assert not startwhen.hit("dropped", {**old, "on": "review"})
    assert not startwhen.hit("review", {**old, "on": "done"})


def test_ticket_new_start_when_makes_a_waiting_ticket_that_prepare_skips(proj, run, new_ticket):
    other = new_ticket("Pricing page")
    code, out, _ = run("ticket", "new", "Announce it", "--start-when", other, "--json", "--by", "human:t")
    assert code == 0
    t = json.loads(out)
    assert t["status"] == "waiting"
    assert t["waiting_on"]["ref"] == other and t["waiting_on"]["on"] == "review"
    assert len(tickets.load(proj, t["id"])["history"]) == 2  # Created, then the wait: one write
    assert "starts when" in (prepare.skip_reason(proj, tickets.load(proj, t["id"])) or "")
    code, out, _ = run("ticket", "new", "Ship it", "--start-when", other, "--event", "done")
    assert code == 0 and "starts by itself when" in out and "is Done" in out


def test_ticket_new_start_when_refuses_before_making_anything(proj, run, new_ticket):
    other = new_ticket("crew")
    _status(proj, other, "review")
    before = len(tickets.list_all(proj))
    code, _, err = run("ticket", "new", "Too late", "--start-when", other)
    assert code == 2 and "already in Review" in err
    code, _, err = run("ticket", "new", "Lost", "--event", "done")
    assert code == 2 and "--event goes with --start-when" in err
    assert len(tickets.list_all(proj)) == before


def test_a_helper_cannot_put_the_start_when_action_on_its_own_question(proj, run, new_ticket):
    tid = new_ticket("lead")
    act = json.dumps({"start_when": {"ref": "X-1", "why": "dropped"}})
    code, _, err = run("ask", tid, "Drop?", "--option", "Drop it too", "--option", "No", "--action", act)
    assert code == 2 and "Only the helper watcher" in err


def test_a_wait_that_replaces_another_says_so(proj, run, new_ticket):
    """ORCH-4626: `orch wait --until` over `--on external:<webhook>` replaced it in silence."""
    tid = new_ticket("hook")
    assert run("wait", tid, "--on", "external:wh_t6039zw0of")[0] == 0
    code, out, _ = run("wait", tid, "--until", "2030-12-23T08:55:00+01:00")
    assert code == 0
    assert "replaced the wait on external wh_t6039zw0of" in out and "keeps one wait" in out
    t = tickets.load(proj, tid)
    assert t["waiting_on"]["kind"] == "time"
    assert "it replaced the wait on external wh_t6039zw0of" in t["history"][-1]["text"]


def test_the_same_wait_again_or_a_first_wait_says_nothing_more(proj, run, new_ticket):
    tid = new_ticket("hook")
    code, out, _ = run("wait", tid, "--on", "external:wh_aaaaaaaaaa")
    assert code == 0 and "replaced" not in out
    code, out, _ = run("wait", tid, "--on", "external:wh_aaaaaaaaaa")
    assert code == 0 and "replaced" not in out
    assert "replaced" not in tickets.load(proj, tid)["history"][-1]["text"]


def test_json_output_names_the_replaced_wait(proj, run, new_ticket):
    tid = new_ticket("hook")
    assert run("wait", tid, "--until", "2030-12-23T08:55:00+01:00")[0] == 0
    code, out, _ = run("wait", tid, "--on", "external:wh_bbbbbbbbbb", "--json")
    assert code == 0 and json.loads(out)["replaced_wait"].startswith("until ")
