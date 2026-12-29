"""ORCH-4502: Run now in a space (the owner's draft D). Several to-dos or tickets start at once; one set to
run after another starts when that one is finished (the start-when wait, woken by the background pass);
the ones over the space's helper limit wait for a free helper (the space's line) and start by themselves;
a bad item refuses the whole call before anything changes; taking one out takes its waiters too."""

import json
import os
import time

import pytest

from orch import runs, runs_live, spaces, spaces_work, tend, tickets
from orch.errors import Refused

BY = "human:tester"


@pytest.fixture
def sent(monkeypatch):
    """runs.start stands in for a helper: the normal claim with this process alive (counted like a run)."""
    started = []

    def fake_start(root, tid, by, **kw):
        runs.claim(root, tid, by, kw.get("agent") or "claude", "oneshot", pid=os.getpid())
        started.append((tid, by, kw.get("model")))
        return {"run": runs.read(root, tid)["run"], "mode": "oneshot", "notes": []}

    monkeypatch.setattr(runs, "start", fake_start)
    return started


def space(proj, name="World Trip 2027"):
    return spaces.create(proj, name, BY)


def todo(proj, sp, text, stage="now"):
    return spaces.todo(proj, sp["id"], BY, text=text, stage=stage)


def finish(proj, tid):
    """The helper is done: its claim goes and the ticket is in Review."""
    runs.release(proj, tid)
    tickets.apply_op(proj, tid, lambda x: x.update(status="review"), by=BY)


def ids(items):
    return {x["item"]: x for x in items}


def test_several_start_at_once_and_one_waits_for_another(proj, sent):
    sp = space(proj)
    for t in ("Book the vaccination appointment", "Visa for Vietnam", "Travel insurance"):
        todo(proj, sp, t)
    out = spaces_work.run_now(
        proj,
        sp["name"],
        [{"item": "d1"}, {"item": "d2", "after": "d1"}, {"item": "d3"}],
        BY,
        model="sonnet",
    )
    rows = ids(out["items"])
    assert rows["d1"]["state"] == "started" and rows["d3"]["state"] == "started"
    assert rows["d2"]["state"] == "after" and rows["d2"]["after"] == rows["d1"]["key"]
    assert [(t, m) for t, _, m in sent] == [
        (rows["d1"]["ticket"], "sonnet"),
        (rows["d3"]["ticket"], "sonnet"),
    ]
    visa = tickets.load(proj, rows["d2"]["ticket"])
    assert visa["status"] == "waiting" and visa["waiting_on"]["kind"] == "ticket"
    s = spaces.load(proj, sp["id"])
    assert s["todos"] == [] and "line" not in s  # every to-do is a ticket now, in its place
    view = {r["id"]: r for r in spaces.view(proj, s)["rows"]}
    assert view[visa["id"]]["after"]["key"] == rows["d1"]["key"]


def test_over_the_limit_they_wait_for_a_free_helper_and_start_by_themselves(proj, sent):
    sp = space(proj)
    for i in range(5):
        todo(proj, sp, f"To-do {i}")
    out = spaces_work.run_now(proj, sp["id"], [{"item": f"d{i}"} for i in range(1, 6)], BY)
    states = [x["state"] for x in out["items"]]
    assert states == ["started", "started", "started", "line", "line"]  # the space's limit is 3
    s = spaces.load(proj, sp["id"])
    waiting = [x["ticket"] for x in s["line"]]
    assert waiting == [out["items"][3]["ticket"], out["items"][4]["ticket"]]
    view = {r["id"]: r for r in spaces.view(proj, s)["rows"]}
    assert view[waiting[0]]["in_line"] == 1 and view[waiting[1]]["in_line"] == 2
    assert spaces_work.start_line(proj) == []  # no room yet
    finish(proj, out["items"][0]["ticket"])
    got = spaces_work.start_line(proj)
    assert [(g["ticket"], g["done"]) for g in got] == [(waiting[0], True)]
    assert sent[-1][:2] == (waiting[0], BY)  # started as the person who pressed Start
    assert [x["ticket"] for x in spaces.load(proj, sp["id"])["line"]] == [waiting[1]]


def test_a_bad_item_refuses_the_whole_call_and_nothing_changes(proj, sent):
    sp = space(proj)
    todo(proj, sp, "Fine")
    todo(proj, sp, "Ticked off")
    spaces.done(proj, sp["id"], "d2", BY)
    before = spaces.load(proj, sp["id"])
    with pytest.raises(Refused, match="Nothing started: The to-do d2 is ticked off"):
        spaces_work.run_now(proj, sp["id"], [{"item": "d1"}, {"item": "d2"}], BY)
    assert spaces.load(proj, sp["id"])["todos"] == before["todos"] and sent == []


@pytest.mark.parametrize(
    "items, words",
    [
        ([], "at least one"),
        ([{"item": "d1"}, {"item": "D1"}], "named twice"),
        ([{"item": "d1", "after": "d1"}], "after itself"),
        ([{"item": "d1", "after": "d9"}], "not one of the ones to run"),
        ([{"item": "d1", "after": "d2"}, {"item": "d2", "after": "d1"}], "wait on each other"),
        ([{"item": f"d{i}"} for i in range(1, 22)], "at most 20"),
    ],
)
def test_the_shape_is_checked_first(proj, sent, items, words):
    sp = space(proj)
    todo(proj, sp, "One")
    todo(proj, sp, "Two")
    with pytest.raises(Refused, match=words):
        spaces_work.run_now(proj, sp["id"], items, BY)
    assert sent == [] and len(spaces.load(proj, sp["id"])["todos"]) == 2


def test_a_start_that_fails_on_the_way_waits_for_a_free_helper(proj, monkeypatch):
    sp = space(proj)
    todo(proj, sp, "A")
    todo(proj, sp, "B")
    calls = []

    def start(root, tid, by, **kw):
        calls.append(tid)
        if len(calls) == 2:
            raise Refused("The helper tool is not set up.")
        runs.claim(root, tid, by, "claude", "oneshot", pid=os.getpid())
        return {"run": "r", "mode": "oneshot", "notes": []}

    monkeypatch.setattr(runs, "start", start)
    out = spaces_work.run_now(proj, sp["id"], [{"item": "d1"}, {"item": "d2"}], BY)
    rows = ids(out["items"])
    assert rows["d1"]["state"] == "started"
    assert rows["d2"]["state"] == "line" and "not set up" in rows["d2"]["why"]
    assert [x["ticket"] for x in spaces.load(proj, sp["id"])["line"]] == [rows["d2"]["ticket"]]


def test_the_woken_after_ticket_keeps_to_the_space_limit(proj, sent):
    sp = space(proj)
    todo(proj, sp, "First")
    todo(proj, sp, "Second")
    todo(proj, sp, "Other")
    out = spaces_work.run_now(
        proj, sp["id"], [{"item": "d1"}, {"item": "d2", "after": "d1"}, {"item": "d3"}], BY
    )
    rows = ids(out["items"])
    assert rows["d2"]["state"] == "after"
    finish(proj, rows["d1"]["ticket"])
    # d3 started, d1 done: one place free of 3 (d3 holds one): the woken d2 starts as a helper of the space
    tend.wakes(proj)
    assert any(t == rows["d2"]["ticket"] for t, _, _ in sent)
    assert tickets.load(proj, rows["d2"]["ticket"])["status"] != "waiting"


def test_the_woken_after_ticket_waits_when_the_space_is_full(proj, sent, monkeypatch):
    sp = space(proj)
    for t in ("First", "Second", "B", "C", "D"):
        todo(proj, sp, t)
    out = spaces_work.run_now(
        proj,
        sp["id"],
        [{"item": "d1"}, {"item": "d2", "after": "d1"}, {"item": "d3"}, {"item": "d4"}],
        BY,
    )
    rows = ids(out["items"])
    finish(proj, rows["d1"]["ticket"])
    spaces_work.send(proj, sp["id"], "d5", BY)  # the freed place is taken before the pass
    tend.wakes(proj)
    s = spaces.load(proj, sp["id"])
    assert rows["d2"]["ticket"] in [x["ticket"] for x in s["line"]]
    assert all(t != rows["d2"]["ticket"] for t, _, _ in sent)


def test_take_out_clears_the_line_and_the_waits_on_it(proj, sent):
    sp = space(proj)
    for i in range(5):
        todo(proj, sp, f"T{i}")
    out = spaces_work.run_now(
        proj,
        sp["id"],
        [{"item": "d1"}, {"item": "d2"}, {"item": "d3"}, {"item": "d4"}, {"item": "d5", "after": "d4"}],
        BY,
    )
    rows = ids(out["items"])
    assert rows["d4"]["state"] == "line" and rows["d5"]["state"] == "after"
    r = spaces_work.take_out(proj, sp["id"], rows["d4"]["key"], BY)
    assert set(r["taken"]) == {rows["d4"]["key"], rows["d5"]["key"]}
    assert "line" not in spaces.load(proj, sp["id"])
    assert tickets.load(proj, rows["d5"]["ticket"])["status"] != "waiting"
    with pytest.raises(Refused, match="does not wait in Run now"):
        spaces_work.take_out(proj, sp["id"], rows["d1"]["key"], BY)


def test_finishing_the_space_empties_its_line(proj, sent):
    sp = space(proj)
    for i in range(4):
        todo(proj, sp, f"T{i}")
    out = spaces_work.run_now(proj, sp["id"], [{"item": f"d{i}"} for i in range(1, 5)], BY)
    for x in out["items"][:3]:
        finish(proj, x["ticket"])
    assert spaces.load(proj, sp["id"]).get("line")  # nothing runs now; one still waits for a free helper
    spaces.finish(proj, sp["id"], BY)
    assert "line" not in spaces.load(proj, sp["id"])
    assert spaces_work.start_line(proj) == []


def test_the_command_line(proj, run, sent):
    sp = space(proj)
    todo(proj, sp, "Book the vaccination appointment")
    todo(proj, sp, "Visa for Vietnam")
    code, out, err = run("space", "run", sp["name"], "d1", "d2", "--after", "d2=d1", "--json", "--by", BY)
    assert code == 0, err
    items = json.loads(out)["items"]
    assert [x["state"] for x in items] == ["started", "after"]
    code, out, err = run("space", "run", sp["name"], "d9", "--after", "d1=d9", "--by", BY)
    assert code == 2 and "not one of the items" in err
    code, out, err = run("space", "unrun", sp["name"], items[1]["key"], "--by", BY)
    assert code == 0 and items[1]["key"] in out


def test_a_damaged_line_is_refused_on_read(proj):
    sp = space(proj)
    assert spaces.problems({**spaces.load(proj, sp["id"]), "line": [{"ticket": "nope", "by": BY}]})
    assert not spaces.problems(
        {**spaces.load(proj, sp["id"]), "line": [{"ticket": "t_abc123", "by": BY, "model": None}]}
    )


# ---- after the outside review --------------------------------------------------------------------------


def test_a_woken_ticket_goes_on_the_line_when_a_send_holds_the_space(proj, sent, monkeypatch):
    from orch.errors import LockBusy

    sp = space(proj)
    todo(proj, sp, "A")
    out = spaces_work.run_now(proj, sp["id"], [{"item": "d1"}], BY)
    tid = out["items"][0]["ticket"]
    runs.release(proj, tid)

    class Busy:
        def __enter__(self):
            raise LockBusy("busy")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(spaces_work, "send_lock", lambda root, sid: Busy())
    assert spaces_work.start_or_line(proj, tid, BY) == "line"
    assert [x["ticket"] for x in spaces.load(proj, sp["id"])["line"]] == [tid]


def test_the_line_size_is_checked_before_anything_changes(proj, sent, monkeypatch):
    monkeypatch.setattr(spaces, "MAX_LINE", 1)
    sp = space(proj)
    todo(proj, sp, "A")
    todo(proj, sp, "B")
    with pytest.raises(Refused, match="Nothing started: at most 1"):
        spaces_work.run_now(proj, sp["id"], [{"item": "d1"}, {"item": "d2"}], BY)
    assert len(spaces.load(proj, sp["id"])["todos"]) == 2 and sent == []


def test_the_model_of_an_after_ticket_is_kept_on_it(proj, sent):
    sp = space(proj)
    todo(proj, sp, "A")
    todo(proj, sp, "B")
    out = spaces_work.run_now(
        proj, sp["id"], [{"item": "d1"}, {"item": "d2", "after": "d1"}], BY, model="opus"
    )
    after = tickets.load(proj, ids(out["items"])["d2"]["ticket"])
    assert after["model"]["name"] == "opus"


def test_a_start_that_fails_from_the_line_leaves_it_and_says_so(proj, sent, monkeypatch):
    sp = space(proj)
    for i in range(4):
        todo(proj, sp, f"T{i}")
    out = spaces_work.run_now(proj, sp["id"], [{"item": f"d{i}"} for i in range(1, 5)], BY)
    waiting = out["items"][3]["ticket"]
    finish(proj, out["items"][0]["ticket"])

    def broken(root, tid, by, **kw):
        raise Refused("The helper tool is not set up.")

    monkeypatch.setattr(runs, "start", broken)
    got = spaces_work.start_line(proj)
    assert [(g["ticket"], g["done"]) for g in got] == [(waiting, False)]
    s = spaces.load(proj, sp["id"])
    assert "line" not in s and "could not start" in s["log"][-1]["text"]


def test_taking_out_a_running_ticket_leaves_its_waiters(proj, sent):
    sp = space(proj)
    todo(proj, sp, "A")
    todo(proj, sp, "B")
    out = spaces_work.run_now(proj, sp["id"], [{"item": "d1"}, {"item": "d2", "after": "d1"}], BY)
    rows = ids(out["items"])
    with pytest.raises(Refused, match="does not wait in Run now"):
        spaces_work.take_out(proj, sp["id"], rows["d1"]["key"], BY)
    assert tickets.load(proj, rows["d2"]["ticket"])["status"] == "waiting"


def test_a_second_wait_neither_hides_the_first_nor_goes_with_it(proj, sent):
    """ORCH-4656: a ticket can wait on several things; waiting_on then shows only one of them (the time)."""
    sp = space(proj)
    todo(proj, sp, "A")
    todo(proj, sp, "B")
    out = spaces_work.run_now(proj, sp["id"], [{"item": "d1"}, {"item": "d2", "after": "d1"}], BY)
    rows = ids(out["items"])
    b = rows["d2"]["ticket"]
    tickets.wait(proj, b, "2099-01-01T08:00:00Z", None, BY, also=True)
    assert tickets.load(proj, b)["waiting_on"]["kind"] == "time"
    row = next(x for x in spaces.view(proj, spaces.load(proj, sp["id"]))["rows"] if x["id"] == b)
    assert row["after"]["key"] == rows["d1"]["key"]
    assert spaces_work.take_out(proj, sp["id"], rows["d2"]["key"], BY)["taken"] == [rows["d2"]["key"]]
    t = tickets.load(proj, b)
    assert t["status"] == "waiting" and [w["kind"] for w in tickets.waits_of(t)] == ["time"]


def test_taking_one_out_leaves_its_waiters_other_ticket_waits(proj, sent):
    sp = space(proj)
    for i in range(5):
        todo(proj, sp, f"T{i}")
    items = [{"item": f"d{i}"} for i in range(1, 5)] + [{"item": "d5", "after": "d4"}]
    rows = ids(spaces_work.run_now(proj, sp["id"], items, BY)["items"])
    e = rows["d5"]["ticket"]
    tickets.wait(proj, e, None, f"ticket:{rows['d1']['key']}", BY, also=True)
    spaces_work.take_out(proj, sp["id"], rows["d4"]["key"], BY)
    t = tickets.load(proj, e)
    assert t["status"] == "waiting" and [w["ref"] for w in tickets.waits_of(t)] == [rows["d1"]["key"]]


def test_the_picked_tool_is_kept_for_every_ticket_that_has_to_wait(proj, sent):
    """ORCH-4850: `orch space run --agent X` reached only the tickets started at once."""
    sp = space(proj)
    for i in range(5):
        todo(proj, sp, f"T{i}")
    items = [{"item": f"d{i}"} for i in range(1, 5)] + [{"item": "d5", "after": "d1"}]
    rows = ids(spaces_work.run_now(proj, sp["id"], items, BY, agent="codex")["items"])
    line, after = rows["d4"]["ticket"], rows["d5"]["ticket"]
    assert rows["d4"]["state"] == "line" and rows["d5"]["state"] == "after"
    assert not spaces.problems(spaces.load(proj, sp["id"]))
    finish(proj, rows["d1"]["ticket"])
    finish(proj, rows["d2"]["ticket"])
    tend.wakes(proj)
    tend.wakes(proj)
    assert {runs.read(proj, x)["agent"] for x in (line, after)} == {"codex"}


def test_no_picked_tool_writes_nothing_new_into_the_line(proj, sent):
    sp = space(proj)
    for i in range(4):
        todo(proj, sp, f"T{i}")
    spaces_work.run_now(proj, sp["id"], [{"item": f"d{i}"} for i in range(1, 5)], BY)
    assert set(spaces.load(proj, sp["id"])["line"][0]) == {"ticket", "by", "model", "at"}


# ---- three small gaps (ORCH-6495) ----------------------------------------------------------------------


def test_an_entry_a_helper_made_counts_toward_the_daily_limit(proj, monkeypatch):
    """The background pass has no helper tool around it: who asked is settled when the entry is made, so a
    person's name given by a helper does not make the later start a person's."""
    from orch import brake

    def fake_start(root, tid, by, **kw):
        brake.check_start(root, tid, by, count=False)
        runs.claim(root, tid, by, "claude", "oneshot", pid=os.getpid())
        brake.count_start(root, tid, by)
        return {"run": "r", "mode": "oneshot", "notes": []}

    monkeypatch.setattr(runs, "start", fake_start)
    sp = space(proj)
    for i in range(5):
        todo(proj, sp, f"T{i}")
    spaces_work.run_now(proj, sp["id"], [{"item": f"d{i}"} for i in range(1, 4)], BY)
    monkeypatch.setenv("ORCH_AGENT", "claude")
    by_helper = spaces_work.run_now(proj, sp["id"], [{"item": "d4"}], BY)["items"][0]
    monkeypatch.delenv("ORCH_AGENT")
    by_person = spaces_work.run_now(proj, sp["id"], [{"item": "d5"}], BY)["items"][0]
    assert (by_helper["state"], by_person["state"]) == ("line", "line")
    for r in [x["ticket"] for x in runs_live.records(proj)]:
        finish(proj, r)
    assert [g["done"] for g in spaces_work.start_line(proj)] == [True, True]
    starts, _ = brake._load(time.time(), proj)
    assert len(starts.get(by_helper["ticket"], [])) == 1  # counted as an automatic start
    assert by_person["ticket"] not in starts  # the person's own start is not


def test_a_run_now_that_is_cut_off_leaves_the_rest_on_the_line(proj, sent, monkeypatch):
    """The process is stopped during the second start: that one and the ones after it are tickets already, so
    they stand in the line and the background pass starts them; the first one is not started again."""
    sp = space(proj)
    for i in range(4):
        todo(proj, sp, f"T{i}")
    whole = runs.start

    class Cut(BaseException):
        pass

    def cut(root, tid, by, **kw):
        if sent:
            raise Cut
        return whole(root, tid, by, **kw)

    monkeypatch.setattr(runs, "start", cut)
    items = [{"item": "d1"}, {"item": "d2"}, {"item": "d3"}, {"item": "d4", "after": "d2"}]
    with pytest.raises(Cut):
        spaces_work.run_now(proj, sp["id"], items, BY, model="sonnet", agent="codex")
    by_title = {t["title"]: t for t in spaces.tickets_of(proj, sp["id"])}
    line = spaces.load(proj, sp["id"])["line"]
    assert [x["ticket"] for x in line] == [by_title["T1"]["id"], by_title["T2"]["id"]]
    assert {(x["model"], x["agent"]) for x in line} == {("sonnet", "codex")}
    assert tickets.load(proj, by_title["T3"]["id"])["status"] == "waiting"  # it runs after T1
    monkeypatch.setattr(runs, "start", whole)
    spaces_work.start_line(proj)
    assert [t for t, _, _ in sent] == [by_title[k]["id"] for k in ("T0", "T1", "T2")]
    assert "line" not in spaces.load(proj, sp["id"])


def test_a_start_that_went_through_leaves_nothing_on_the_line(proj, sent):
    sp = space(proj)
    todo(proj, sp, "A")
    spaces_work.run_now(proj, sp["id"], [{"item": "d1"}], BY)
    s = spaces.load(proj, sp["id"])
    assert "line" not in s and not any(spaces_work.FREE_WORDS in x["text"] for x in s["log"])


def test_taking_one_out_names_the_waits_it_still_has(proj, run, sent):
    sp = space(proj)
    for t in ("A", "B", "C"):
        todo(proj, sp, t)
    items = [{"item": "d1"}, {"item": "d2", "after": "d1"}, {"item": "d3", "after": "d1"}]
    rows = ids(spaces_work.run_now(proj, sp["id"], items, BY)["items"])
    tickets.wait(proj, rows["d2"]["ticket"], "2099-01-01T08:00:00Z", None, BY, also=True)
    code, out, err = run("space", "unrun", sp["name"], rows["d2"]["key"], "--by", BY)
    assert code == 0, err
    assert f"{rows['d2']['key']} still waits until" in out and "starts later" in out
    code, out, err = run("space", "unrun", sp["name"], rows["d3"]["key"], "--json", "--by", BY)
    assert code == 0 and json.loads(out)["waits"] == {}
