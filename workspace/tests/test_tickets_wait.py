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
    assert "can start when it is Done" in line  # ORCH-5105: nothing here starts it by itself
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
    assert "waits until" in (prepare.skip_reason(proj, tickets.load(proj, t["id"])) or "")
    code, out, _ = run("ticket", "new", "Ship it", "--start-when", other, "--event", "done")
    assert code == 0 and "Waiting until" in out and "is Done" in out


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
    assert "replaced the wait on external wh_t6039zw0of" in out and "--also" in out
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


# ------------------------------------------------------------ ORCH-5105: no promise when nothing starts it


def _starter(monkeypatch, on=True):
    """An add-on that starts waiting tickets is on here (its manifest says so)."""
    from orch import addons

    real = addons.active_manifests
    monkeypatch.setattr(
        addons, "active_manifests", lambda root: {**real(root), "x": {"starts_waiting": on, "background": 0}}
    )


def test_without_an_addon_that_starts_waits_new_and_wait_say_how_it_starts(proj, run, new_ticket):
    other = new_ticket("crew")
    okey = tickets.load(proj, other).get("key") or other
    out = run("ticket", "new", "Announce it", "--start-when", other)[1]
    assert "by itself when" not in out
    assert f"Waiting until {okey} is in Review. Nothing starts it by itself here" in out
    assert "orch run start" in out
    tid = new_ticket("lead")
    out = run("wait", tid, "--on", f"ticket:{other}")[1]
    key = tickets.load(proj, tid).get("key") or tid
    assert f"Nothing starts it by itself here, so start it then: orch run start {key}" in out
    assert "can start when it is in Review" in tickets.load(proj, tid)["history"][-1]["text"]


def test_a_wait_that_is_over_can_start_now_in_show_and_needs(proj, run, new_ticket, monkeypatch):
    other, tid = new_ticket("crew"), new_ticket("lead")
    run("wait", tid, "--on", f"ticket:{other}")
    key, okey = (tickets.load(proj, x).get("key") or x for x in (tid, other))
    assert "can start now" not in run("ticket", "show", tid)[1]
    assert tid not in [r["ticket"] for r in json.loads(run("needs", "--json")[1])]
    _status(proj, other, "review")
    assert f"It can start now, {okey} is in Review: orch run start {key}" in run("ticket", "show", tid)[1]
    row = next(r for r in json.loads(run("needs", "--json")[1]) if r["ticket"] == tid)
    assert row["kind"] == "overdue-wait" and row["cli"] == f"orch run start {key}"
    assert row["text"] == f"It can start now: {okey} is in Review."
    _starter(monkeypatch)  # an add-on starts it within a minute: nothing for a person to do
    assert "start now" not in run("ticket", "show", tid)[1]
    assert tid not in [r["ticket"] for r in json.loads(run("needs", "--json")[1])]


def test_with_an_addon_that_starts_waits_the_words_stay(proj, run, new_ticket, monkeypatch):
    _starter(monkeypatch)
    other = new_ticket("crew")
    assert "it starts by itself when" in run("ticket", "new", "Announce it", "--start-when", other)[1]
    out = run("wait", new_ticket("lead"), "--on", f"ticket:{other}")[1]
    assert "Nothing starts it" not in out


def test_an_addon_that_starts_no_waits_changes_nothing(proj, monkeypatch):
    from orch import startwhen

    _starter(monkeypatch, on=False)
    assert startwhen.starts_waits(proj) is False


def test_a_merged_pull_request_says_the_ticket_can_start(proj, run, new_ticket, queue_on):
    url, tid = "https://github.com/o/r/pull/9", new_ticket("lead")
    run("ref", "add", tid, url)
    code, out, err = run("wait", tid, "--on", f"pr:{url}")
    assert code == 0, err
    assert "Nothing starts it by itself here" in out
    tickets.ref_set(proj, tid, url, "merged", "agent:pull-requests")
    assert f"It can start now, pull request {url} is merged: orch run start" in run("ticket", "show", tid)[1]
    assert tid in [r["ticket"] for r in json.loads(run("needs", "--json")[1])]


def test_needs_asks_once_whether_anything_starts_waits(proj, run, new_ticket, monkeypatch):
    """Reading every add-on's manifest costs a few ms: once per `orch needs`, not once per waiting ticket."""
    from orch import needs, startwhen

    other = new_ticket("crew")
    for name in ("lead", "sound", "light"):
        run("wait", new_ticket(name), "--on", f"ticket:{other}")
    _status(proj, other, "review")
    asked, real = [], startwhen.starts_waits
    monkeypatch.setattr(startwhen, "starts_waits", lambda root: asked.append(1) or real(root))
    rows = [r for r in needs.core_rows(proj) if r["kind"] == "overdue-wait"]
    assert len(rows) == 3 and len(asked) == 1
