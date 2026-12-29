"""ORCH-6255: the one list of what a helper still has to read (orch.toread): what is on it, who takes it off,
and how the lists of an older orch move onto it and back without losing or repeating anything."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_relay_client import PEER, connect, msg

from orch import relay, relay_inbox, relayask, runs, startrule, tickets, toread, webhookcheck

ME = "human:tester"
TASK = "m_task000000000001"


def _ticket(proj, title="Kitchen", status=None):
    tid = tickets.create(proj, title, ME)["id"]
    if status:
        tickets.set_status(proj, tid, status, ME)
    return tid


def _peer_text(proj, run, rel, mid="m_text000000000001", title="Kitchen"):
    """A workspace's answer to what this ticket asked it: it may start the helper there."""
    tid = _ticket(proj, title)
    code, _, err = run("relay", "send", PEER, "Which colour?", "--ticket", tid)
    assert code == 0, err
    rel.inbox.append(msg(mid, "text", {"text": "Green, or do you want blue?"}, reply_to=rel.sent[-1]["id"]))
    assert run("relay", "inbox")[0] == 0
    row = next(r for r in relay.pickups(proj) if r["id"] == mid)
    assert row["ticket"] == tid and not row.get("hold")
    return tid, mid


def _waits(proj, **kw):
    return {(r["ticket"], i["kind"]) for r in toread.rows(proj, relay=True, **kw) for i in r["items"]}


def _ids(proj, tid):
    return [i["id"] for r in toread.rows(proj, relay=True, only=tid) for i in r["items"]]


def _file(proj):
    return relay._pickups_path(proj)


def _older_wrote_it(proj, tid):
    """The ticket's input as an older orch writes it: no `wake`."""
    p = runs.pending_path(proj, tid)
    rows = [json.loads(x) for x in p.read_text().splitlines()]
    p.write_text("".join(json.dumps({k: v for k, v in r.items() if k != "wake"}) + "\n" for r in rows))


def _older_would_start(proj):
    """The messages an older automation starts a helper for: no run, reason or hold (peer_pickups)."""
    data = json.loads(_file(proj).read_text())
    return [k for k, v in data.items() if not (v.get("run") or v.get("not_started") or v.get("hold"))]


# ---------------------------------------------------------------- what is on the list


def test_everything_that_comes_in_is_on_the_one_list_until_it_is_read(proj, run, rel):
    connect(run, rel)
    peer, _ = _peer_text(proj, run, rel)
    mine, hook = _ticket(proj, "Mine", "ready"), _ticket(proj, "Hook")
    runs.pending_add(proj, mine, ME, "message", "Paint it green")
    toread.add(proj, hook, "webhook", "m_hook000000000001", toread.NOTE_LINE, note="a call")
    assert _waits(proj) == {(peer, "peer_text"), (mine, "queued"), (hook, "webhook")}
    for tid in (peer, mine, hook):
        runs.mark_delivered(proj, tid, _ids(proj, tid))
    assert _waits(proj) == set()


def test_without_the_relay_only_the_persons_and_the_phones_wait(proj, run, rel):
    connect(run, rel)
    _peer_text(proj, run, rel)
    t = _ticket(proj, "From the phone")
    toread.phone_ticket(proj, t, "m_phone00000000001")
    assert [(r["ticket"], r["items"][0]["kind"]) for r in toread.rows(proj)] == [(t, "phone_ticket")]


def test_lines_that_never_start_a_helper_are_not_on_it(proj):
    tid = _ticket(proj, status="ready")
    runs.pending_add(proj, tid, "agent:watcher", "message", "a nudge")
    runs.pending_add(proj, tid, "orch", "event", "go on")
    runs.pending_add(proj, tid, ME, "answer", "discarded", starts=False)
    runs.pending_add(proj, tid, "agent:automation", "event", "in line", "slots")
    assert toread.rows(proj, relay=True) == []


def test_taking_the_words_back_takes_the_start_back(proj):
    tid = _ticket(proj, status="ready")
    item = runs.pending_add(proj, tid, ME, "message", "Paint it green")
    assert _ids(proj, tid) == [item["id"]]
    runs.unsend_input(proj, tid, item["id"])
    assert _ids(proj, tid) == []


@pytest.mark.parametrize(
    "says", [{"hold": "q1"}, {"not_started": "declined"}, {"run": "r_1"}, {"ticket": "t_elsewhere1"}, None]
)
def test_a_workspaces_text_waits_only_as_its_row_says(proj, run, rel, says):
    """The person's OK, a No, the stop after two passes and a move stand on the row. No row: no start."""
    connect(run, rel)
    tid, mid = _peer_text(proj, run, rel)
    assert _ids(proj, tid)
    data = json.loads(_file(proj).read_text())
    if says is None:
        data = {}
    else:
        data[mid].update(says)
    _file(proj).write_text(json.dumps(data))
    assert _ids(proj, tid) == []


def test_a_request_waits_for_the_persons_do_it(proj, run, rel):
    connect(run, rel)
    rel.inbox.append(msg("m_reqs000000000001", "text", {"text": "Please check our invoice"}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert row["hold"] and _ids(proj, row["ticket"]) == []
    q = next(q for q in tickets.load(proj, row["ticket"])["questions"] if q["id"] == row["hold"])
    code, _, err = run("answer", row["ticket"], q["id"], q["options"][0])
    assert code == 0, err
    relayask.apply_answers(proj)
    assert _waits(proj) == {(row["ticket"], "peer_text")}


def test_a_persons_stop_holds_their_words(proj):
    from orch import runs_live

    tid = _ticket(proj, status="ready")
    item = runs.pending_add(proj, tid, ME, "message", "Paint it green")
    runs_live._write_held(proj, tid, [item["id"]], stopped=True)
    assert _ids(proj, tid) == []


# ---------------------------------------------------------------- one start, once


def test_two_passes_at_once_start_one_helper(proj, monkeypatch):
    tid = _ticket(proj, status="ready")
    i = runs.pending_add(proj, tid, ME, "message", "Paint it green")["id"]
    assert toread.mark(proj, tid, [i], "began")["ids"] == [i]
    toread.mark(proj, tid, [i], "taken", run="r_1")
    monkeypatch.setattr(runs, "read", lambda *a, **k: {"run": "r_1"})  # its helper holds the ticket
    assert toread.mark(proj, tid, [i], "began")["ids"] == [], "the second pass, which had looked before"


def test_a_stop_after_began_is_tried_again_but_not_for_ever(proj):
    tid = _ticket(proj, status="ready")
    i = runs.pending_add(proj, tid, ME, "message", "Paint it green")["id"]
    for _ in range(toread.TRIES):
        assert _ids(proj, tid) == [i]
        toread.mark(proj, tid, [i], "began")  # and the computer stops here
    assert _ids(proj, tid) == []
    assert runs.undelivered(proj, tid), "the words stay for the next helper"


def test_read_before_the_start_is_written_down_starts_nothing(proj):
    tid = _ticket(proj, status="ready")
    i = runs.pending_add(proj, tid, ME, "message", "Paint it green")["id"]
    runs.mark_delivered(proj, tid, [i])
    assert toread.mark(proj, tid, [i], "began")["ids"] == []


def test_a_persons_words_get_three_failed_starts_and_one_line(proj):
    tid = _ticket(proj, status="ready")
    i = runs.pending_add(proj, tid, ME, "message", "Paint it green")["id"]
    assert [toread.mark(proj, tid, [i], "failed")["spent"] for _ in range(3)] == [[], [], [i]]
    assert _ids(proj, tid) == [] and len(runs.undelivered(proj, tid)) == 1


def test_a_given_up_pointer_goes_and_leaves_the_note(proj, run, rel):
    connect(run, rel)
    tid = _ticket(proj)
    toread.add(proj, tid, "webhook", "m_hook000000000001", toread.NOTE_LINE, note="a call")
    toread.mark(proj, tid, _ids(proj, tid), "failed", why="no helper is set yet")
    assert runs.undelivered(proj, tid) == []
    assert [h["text"] for h in tickets.load(proj, tid)["history"]].count("a call") == 1


def test_a_pointer_is_no_waiting_message_on_any_screen(proj, run):
    tid = _ticket(proj)
    toread.phone_ticket(proj, tid, "m_phone00000000001")
    code, out, _ = run("run", "status", tid)
    assert code == 0 and "waiting" not in out and "No run is active" in out


# ---------------------------------------------------------------- a stop between two steps


def test_a_webhook_call_is_on_the_list_before_it_leaves_the_inbox(proj, run, rel, monkeypatch):
    connect(run, rel)
    tid, mid = _ticket(proj), "m_hook000000000001"
    rel.inbox.append({**msg(mid, "webhook", {"payload": "x"}), "from": "webhook:wh_1"})
    run("relay", "inbox")
    real = relay._mark_seen

    def stop(*a):
        raise KeyboardInterrupt

    monkeypatch.setattr(relay, "_mark_seen", stop)
    with pytest.raises(KeyboardInterrupt):
        toread.take(proj, "webhook", mid, "the call", tid)
    assert mid not in relay.seen(proj) and _waits(proj) == {(tid, "webhook")}
    monkeypatch.setattr(relay, "_mark_seen", real)
    toread.take(proj, "webhook", mid, "the call", tid)  # the next pass takes it again
    assert mid in relay.seen(proj) and len(runs.undelivered(proj, tid)) == 1
    assert [h["text"] for h in tickets.load(proj, tid)["history"]].count("the call") == 1


def test_an_allowed_task_is_on_the_list_before_it_counts_as_read(proj, run, rel, monkeypatch):
    connect(run, rel)
    tid = _ticket(proj)
    rel.inbox.append(msg(TASK, "delegate", {"title": "Check the disks", "checklist": []}))
    run("relay", "inbox")
    monkeypatch.setattr(relay_inbox, "allowed", lambda *a, **k: True)
    monkeypatch.setattr(relay_inbox, "_ticket_by_message", lambda *a, **k: tid)
    seen_then = []
    real = toread.add
    monkeypatch.setattr(
        toread, "add", lambda *a, **k: seen_then.append(TASK in relay.seen(proj)) or real(*a, **k)
    )
    assert toread.take(proj, "peer_task", TASK, "their words") == {"ticket": tid}
    assert seen_then == [False] and TASK in relay.seen(proj) and _waits(proj) == {(tid, "peer_task")}


def test_a_released_call_is_on_the_list_before_its_text_goes(proj, run, rel, monkeypatch):
    connect(run, rel)
    tid, mid = _ticket(proj), "m_hook000000000002"
    webhookcheck._calls_edit(
        proj, lambda d: d.update({mid: {"state": "released", "ticket": tid, "webhook": "wh_1", "text": "x"}})
    )
    monkeypatch.setattr(webhookcheck, "started", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        toread.take(proj, "webhook_released", mid, "x", tid)
    assert _waits(proj) == {(tid, "webhook_released")}
    assert [r["message"] for r in webhookcheck.settle(proj)] == [mid], "still there: taken again"


# ---------------------------------------------------------------- the update: the old lists move over


def test_an_update_with_full_old_lists_loses_nothing_and_repeats_nothing(proj, run, rel):
    connect(run, rel)
    fresh, off, taken, read, back = (
        _peer_text(proj, run, rel, f"m_text00000000000{n}", f"T{n}")[0] for n in range(1, 6)
    )
    data = json.loads(_file(proj).read_text())
    where = {v["ticket"]: k for k, v in data.items()}
    data[where[off]]["not_started"] = toread.SWITCHED_OFF
    data[where[taken]]["run"] = "r_old"
    _file(proj).write_text(json.dumps(data))
    for tid in where:
        _older_wrote_it(proj, tid)
    runs.mark_delivered(proj, read, [i["id"] for i in runs.undelivered(proj, read)])
    runs.pending_discard(proj, back, runs.undelivered(proj, back)[0]["id"])

    want = {(fresh, "peer_text"), (off, "peer_text")}
    assert _waits(proj) == want and _waits(proj) == want, "a second look changes nothing"
    # what needs no start says so on its row: an older orch that runs again starts nothing for it either
    assert set(_older_would_start(proj)) == {where[fresh]}


def test_a_stop_in_the_middle_of_the_move_is_finished_by_the_next_look(proj, run, rel, monkeypatch):
    connect(run, rel)
    tids = [_peer_text(proj, run, rel, f"m_text00000000000{n}", f"T{n}")[0] for n in range(1, 4)]
    for tid in tids:
        _older_wrote_it(proj, tid)
    real, n = toread.set_wake, []

    def stops(*a, **k):
        n.append(1)
        if len(n) == 2:
            raise KeyboardInterrupt
        return real(*a, **k)

    monkeypatch.setattr(toread, "set_wake", stops)
    with pytest.raises(KeyboardInterrupt):
        toread.rows(proj, relay=True)
    assert set(_older_would_start(proj)) == set(json.loads(_file(proj).read_text())), "old list untouched"
    assert _waits(proj) == {(t, "peer_text") for t in tids}


def test_a_run_that_ended_meanwhile_took_nothing(proj, run, rel):
    """The pass asked, then started others for minutes: that run is gone and never read it, so it waits on."""
    connect(run, rel)
    tid, _ = _peer_text(proj, run, rel)
    assert run("run", "claim", tid)[0] == 0
    row = toread.rows(proj, relay=True, only=tid)[0]
    ids = [i["id"] for i in row["items"]]
    assert row["running"] and run("run", "release", tid)[0] == 0
    assert toread.mark(proj, tid, ids, "reading", run=row["run"])["ids"] == []
    assert _ids(proj, tid) == ids
    assert run("run", "claim", tid)[0] == 0
    row = toread.rows(proj, relay=True, only=tid)[0]
    assert toread.mark(proj, tid, ids, "reading", run=row["run"])["ids"] == ids and _ids(proj, tid) == []


def test_a_file_that_cannot_be_read_for_a_moment_gives_nothing_up(proj, run, rel, monkeypatch):
    """Windows, OneDrive: neither the row says "taken back", nor is what waits saved over."""
    connect(run, rel)
    tid, mid = _peer_text(proj, run, rel)
    path, real, bad = runs.pending_path(proj, tid), Path.read_text, [True]

    def read_text(self, *a, **k):
        if bad and self == path:
            raise PermissionError("sharing violation")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(runs.time, "sleep", lambda s: None)
    toread.rows(proj, relay=True)
    with pytest.raises(PermissionError):
        runs.pending_add(proj, tid, ME, "message", "One more")
    with pytest.raises(PermissionError):
        runs.mark_delivered(proj, tid, ["p_other00001"])
    bad.clear()
    assert _waits(proj) == {(tid, "peer_text")} and _older_would_start(proj) == [mid]


def test_a_moved_message_keeps_its_row(proj, run, rel):
    connect(run, rel)
    tid, mid = _peer_text(proj, run, rel)
    toread._shadow(proj, "t_elsewhere1", [mid], "no", None, "its words were taken back")
    assert _ids(proj, tid)


# ---------------------------------------------------------------- going back a version


def test_an_older_orch_finds_what_still_waits_and_only_that(proj, run, rel):
    connect(run, rel)
    peer, mid = _peer_text(proj, run, rel)
    hook, task = _ticket(proj, "Hook"), _ticket(proj, "Task")
    toread.add(proj, hook, "webhook", "m_hook000000000001", toread.NOTE_LINE, note="a call")
    toread.add(proj, task, "peer_task", TASK, toread.NOTE_LINE, note="a task")
    assert set(_older_would_start(proj)) == {mid, "m_hook000000000001", TASK}
    for tid in (peer, hook):
        toread.mark(proj, tid, _ids(proj, tid), "began")
        toread.mark(proj, tid, _ids(proj, tid), "taken", run="r_new")
    assert _older_would_start(proj) == [TASK]
    assert [r["id"] for r in relay.pickups(proj)] == [mid], "their rows are on no screen"
    # and forward again: the older orch started the task's helper and wrote it on the row
    toread.pickup_started(proj, TASK, "r_old")
    assert _waits(proj) == set(), "not started a second time"


def test_an_older_orch_on_a_switched_off_ticket_leaves_the_call_waiting(proj, run, rel):
    connect(run, rel)
    tid = _ticket(proj, "Hook")
    toread.add(proj, tid, "webhook", "m_hook000000000001", toread.NOTE_LINE, note="a call")
    toread.pickup_started(
        proj, "m_hook000000000001", None, toread.SWITCHED_OFF
    )  # as its peer_pickups says it
    assert _waits(proj) == {(tid, "webhook")}


def test_a_call_a_helper_read_first_is_no_start_for_an_older_orch(proj, run, rel):
    connect(run, rel)
    tid = _ticket(proj, "Hook")
    toread.add(proj, tid, "webhook", "m_hook000000000001", toread.NOTE_LINE, note="a call")
    runs.mark_delivered(proj, tid, _ids(proj, tid))
    assert _waits(proj) == set() and _older_would_start(proj) == []


def test_a_text_that_just_came_starts_a_helper_only_for_who_may_start_work(proj, monkeypatch):
    """A phone's person who may only write: their new text is kept and starts nothing until they may
    start work. Who writes never makes a helper's line a phone's text."""
    gid = tickets.ensure_general(proj, ME)
    may = [False]
    monkeypatch.setattr(runs, "_writer_may", lambda root, i: may[0])
    item = runs.pending_add(proj, gid, "Lea phone", "message", "Hi", "phone", phone="ph_lea00000001")
    assert toread.set_wake(proj, gid, item["id"], "phone_text")
    assert _ids(proj, gid) == []
    assert [i["id"] for i in runs.undelivered(proj, gid)] == [item["id"]], "kept for the next helper"
    may[0] = True
    assert _waits(proj) == {(gid, "phone_text")}
    toread.mark(proj, gid, [item["id"]], "began")
    toread.mark(proj, gid, [item["id"]], "taken", run="r_1")
    runs.mark_delivered(proj, gid, [item["id"]])
    assert _ids(proj, gid) == []
    line = runs.pending_add(proj, gid, "agent:claude", "message", "Start me")
    toread.set_wake(proj, gid, line["id"], "phone_text")
    assert _ids(proj, gid) == [], "a helper's line is never a phone's text"


def test_every_kind_of_the_list_is_a_line_of_the_one_rule():
    assert {*toread.ONCE, *toread.RELAY, toread.QUEUED, "phone_text"} <= set(startrule.RULES)
