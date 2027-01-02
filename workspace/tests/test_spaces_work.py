"""ORCH-4226: helpers in a space. `orch space send` sends a helper off on a ticket or a to-do (a to-do becomes
a ticket first); the lead helper holds several tickets through the normal claim (`orch space hold`), let go on
`orch space release`, a stale heartbeat or a finished ticket; limits (lead counts once, per space 3, the
workspace's limit, Usage and Monitor) refuse in plain words; races between the lead and a sent-off helper are
decided by the one claim lock."""

import json
import os
import threading
import time

import pytest

from orch import config, runs, runs_live, spaces, spaces_work, startask, tend, tickets
from orch.errors import Refused

BY = ("--by", "human:tester")
LEAD = "agent:claude"
ME = (os.getpid(), runs.pid_started(os.getpid()))  # a claimant that is alive: this test process


def ok(run, *argv):
    code, out, err = run(*argv, "--json", *BY)
    assert code == 0, err
    return json.loads(out)


def refused(run, *argv) -> str:
    code, _, err = run(*argv, *BY)
    assert code == 2, err
    return err


@pytest.fixture
def sent(monkeypatch):
    """runs.start stands in for a real helper: it takes the normal claim with this process as the helper,
    so the claim is alive and counted like a started one-step run. Returns the list of started tickets."""
    started = []

    def fake_start(root, tid, by, **kw):
        assert kw.get("addons_win") is True  # a send lets Usage and Monitor refuse
        runs.claim(root, tid, by, "claude", "oneshot", pid=os.getpid())
        started.append((tid, kw.get("model")))
        return {"run": runs.read(root, tid)["run"], "mode": "oneshot", "notes": []}

    monkeypatch.setattr(runs, "start", fake_start)
    return started


def space(proj, name="Bachelor Thesis"):
    return spaces.create(proj, name, "human:tester")


def tk(proj, sp, title):
    return tickets.create(proj, title, "human:tester", space=sp["id"])


# ---- send -------------------------------------------------------------------------------------------------


def test_send_starts_a_normal_run_on_a_ticket_of_the_space(proj, run, sent):
    sp = space(proj)
    t = tk(proj, sp, "Write the intro")
    out = ok(run, "space", "send", sp["name"], t["key"], "--model", "sonnet")
    assert out["ticket"] == t["id"] and out["made"] is False
    assert sent == [(t["id"], "sonnet")]
    assert runs.read(proj, t["id"])["by"] == "human:tester"
    assert "Sent a helper off on" in spaces.load(proj, sp["id"])["log"][-1]["text"]


def test_send_a_todo_makes_it_a_ticket_in_its_place_with_its_files(proj, run, sent, tmp_path):
    sp = space(proj)
    first = tk(proj, sp, "Before")
    f = tmp_path / "notes.txt"
    f.write_text("sources\n", encoding="utf-8")
    spaces.todo(proj, sp["id"], "human:tester", text="Read the papers", stage="now", files=[str(f)])
    out = ok(run, "space", "send", sp["id"], "d1")
    tid = out["ticket"]
    assert out["made"] is True and sent == [(tid, None)]
    s = spaces.load(proj, sp["id"])
    assert s["todos"] == [] and s["stage"][tid] == "now"
    assert s["order"] == [tid] and first["id"] not in s["stage"]  # in the to-do's place
    t = tickets.load(proj, tid)
    assert t["title"] == "Read the papers" and t["space"] == sp["id"]
    assert (proj / ".orch" / "tickets" / tid / "artifacts" / "notes.txt").is_file()
    assert not (spaces.files_dir(proj, sp["id"]) / "notes.txt").exists()


def test_send_a_todo_keeps_its_note_and_its_whole_text_on_the_ticket(proj, run, sent):
    """Found by reading (round 2): the note was dropped, and a text over 200 characters lost its end."""
    sp = space(proj)
    note = "Window seats.\nNot before 9 am."
    spaces.todo(proj, sp["id"], "human:tester", text="Book the flights", note=note)
    long = "Compare the three offers for the roof " + "and write down what each one leaves out " * 6
    spaces.todo(proj, sp["id"], "human:tester", text=long.strip(), note="Ask Anna first.")
    assert 200 < len(long.strip()) <= spaces.MAX_TODO
    a = tickets.load(proj, ok(run, "space", "send", sp["id"], "d1")["ticket"])
    assert a["title"] == "Book the flights" and a["note"] == note
    b = tickets.load(proj, ok(run, "space", "send", sp["id"], "d2")["ticket"])
    assert b["title"] == long.strip()[:200].strip()
    assert long.strip() in b["note"] and b["note"].endswith("Ask Anna first.")


def test_send_refuses_plainly(proj, run, sent):
    sp = space(proj)
    other = tickets.create(proj, "Not in it", "human:tester")
    assert "is not in" in refused(run, "space", "send", sp["id"], other["key"])
    assert "no to-do d7" in refused(run, "space", "send", sp["id"], "d7")
    t = tk(proj, sp, "Twice")
    ok(run, "space", "send", sp["id"], t["key"])
    assert "already works on" in refused(run, "space", "send", sp["id"], t["key"])
    assert "model is one of" in refused(run, "space", "send", sp["id"], t["key"], "--model", "gpt")
    assert len(sent) == 1


def test_a_refused_start_after_a_todo_keeps_the_new_ticket_and_says_so(proj, monkeypatch):
    sp = space(proj)
    spaces.todo(proj, sp["id"], "human:tester", text="Draft the outline")
    monkeypatch.setattr(
        runs, "start", lambda *a, **k: (_ for _ in ()).throw(Refused("No helper sent: busy."))
    )
    with pytest.raises(Refused, match="The to-do is now the ticket"):
        spaces_work.send(proj, sp["id"], "d1", "human:tester")
    assert spaces.load(proj, sp["id"])["todos"] == []
    assert [t["title"] for t in spaces.tickets_of(proj, sp["id"])] == ["Draft the outline"]


def test_usage_or_monitor_wait_refuses_a_send_even_for_a_person(proj, monkeypatch):
    t = tickets.create(proj, "T", "human:tester")

    def wait(*a, **k):
        raise startask.Wait("monitor", "Monitor: the computer is busy", None)

    monkeypatch.setattr(startask, "ask", wait)
    notes: list = []
    with pytest.raises(Refused, match="No helper sent: Monitor: the computer is busy"):
        runs._ask_addons(proj, t["id"], "human:tester", None, "claude", False, notes, addons_win=True)
    # without it a person's own start still goes on with a note (unchanged)
    assert runs._ask_addons(proj, t["id"], "human:tester", None, "claude", False, notes)[0] == "claude"
    assert notes and notes[-1].startswith("Started anyway")


# ---- the lead holds several tickets ---------------------------------------------------------------------


def hold(proj, sp, *refs):
    return spaces_work.hold(proj, sp["id"], list(refs), LEAD, "claude", claimant=ME)


def test_lead_holds_several_tickets_through_the_normal_claim(proj):
    sp = space(proj)
    a, b, c = (tk(proj, sp, x) for x in ("A", "B", "C"))
    out = hold(proj, sp, a["key"], b["key"], c["key"])
    assert out["held"] == [a["key"], b["key"], c["key"]] and not out["refused"]
    for t in (a, b, c):
        rec = runs.read(proj, t["id"])
        assert rec["lead"] == sp["id"] and rec["hand"] is True and runs.snapshot(proj, t["id"]).held
        assert tickets.load(proj, t["id"])["status"] == "active"
    h = spaces_work.helpers(proj, sp["id"])
    assert h["count"] == 1 and len(h["lead"]) == 3
    # the workspace counts the lead once too
    assert len([r for r in runs_live.oneshot_alive(proj) if r.get("lead") == sp["id"]]) == 1


def test_hold_again_is_the_heartbeat(proj, monkeypatch):
    sp = space(proj)
    a = tk(proj, sp, "A")
    hold(proj, sp, a["key"])
    before = runs.read(proj, a["id"])["renewed_at"]
    time.sleep(1.1)
    out = hold(proj, sp)
    assert out["renewed"] == [a["key"]]
    assert runs.read(proj, a["id"])["renewed_at"] > before


def test_release_lets_go_only_the_leads_claims(proj, sent):
    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    hold(proj, sp, a["key"])
    spaces_work.send(proj, sp["id"], b["key"], "human:tester")
    assert spaces_work.release(proj, sp["id"], [], LEAD) == [a["key"]]
    assert runs.read(proj, a["id"]) is None
    assert runs.read(proj, b["id"]) is not None  # the sent-off helper keeps its ticket
    assert tickets.load(proj, a["id"])["status"] == "ready"  # no helper on it any more
    assert spaces_work.release(proj, sp["id"], [b["key"]], LEAD) == []


def test_finished_ticket_is_let_go(proj):
    sp = space(proj)
    a = tk(proj, sp, "A")
    hold(proj, sp, a["key"])
    tickets.set_summary(proj, a["id"], "Wrote it.", LEAD)
    tickets.set_status(proj, a["id"], "done", LEAD)  # a helper's done: Review
    assert tickets.load(proj, a["id"])["status"] == "review"
    assert runs.read(proj, a["id"]) is None


def test_stale_heartbeat_or_stopped_lead_is_freed_by_run_tend(proj, monkeypatch):
    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    hold(proj, sp, a["key"])
    gone = (999_999, None)  # a lead session that stopped
    spaces_work.hold(proj, sp["id"], [b["key"]], LEAD, "claude", claimant=gone)
    monkeypatch.setattr(runs, "_running", lambda pid, started: pid == os.getpid())
    now = time.time()
    freed = {x["ticket"] for x in runs_live.free_leftovers(proj, now)}
    assert freed == {b["id"]}  # the stopped one at once; the fresh heartbeat stays
    freed = {x["ticket"] for x in runs_live.free_leftovers(proj, now + runs.lease_seconds() + 60)}
    assert freed == {a["id"]}
    assert spaces_work.helpers(proj, sp["id"])["count"] == 0


def test_a_ticket_that_left_the_space_is_freed(proj):
    sp = space(proj)
    a = tk(proj, sp, "A")
    hold(proj, sp, a["key"])
    spaces.set_space_of(proj, a["id"], None, "human:tester", "out")
    assert runs.stale_hand_claim(proj, a["id"]) is not None
    assert runs.read(proj, a["id"]) is None


def test_finish_lets_the_lead_go_but_waits_for_sent_helpers(proj, sent):
    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    hold(proj, sp, a["key"])
    spaces_work.send(proj, sp["id"], b["key"], "human:tester")
    with pytest.raises(Refused, match="A helper works on"):
        spaces.finish(proj, sp["id"], "human:tester")
    assert runs.read(proj, a["id"])["lead"] == sp["id"]  # a refused finish takes nothing away
    runs.release(proj, b["id"])
    spaces.finish(proj, sp["id"], "human:tester")
    assert runs.read(proj, a["id"]) is None


def test_hold_refuses_a_ticket_a_helper_works_on_and_takes_the_rest(proj, sent):
    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    spaces_work.send(proj, sp["id"], a["key"], "human:tester")
    out = hold(proj, sp, a["key"], b["key"])
    assert out["held"] == [b["key"]]
    assert out["refused"][0]["ticket"] == a["key"]
    assert runs.lead_of(runs.read(proj, a["id"])) is None


def test_send_refuses_a_ticket_the_lead_holds(proj, run, sent):
    sp = space(proj)
    a = tk(proj, sp, "A")
    hold(proj, sp, a["key"])
    assert "lead helper of" in refused(run, "space", "send", sp["id"], a["key"])
    assert sent == []


# ---- limits -----------------------------------------------------------------------------------------------


def test_space_limit_counts_the_lead_once(proj, sent):
    sp = space(proj)
    ts = [tk(proj, sp, f"T{i}") for i in range(6)]
    hold(proj, sp, *(t["key"] for t in ts[:3]))  # the lead: one place for three tickets
    spaces_work.send(proj, sp["id"], ts[3]["key"], "human:tester")
    spaces_work.send(proj, sp["id"], ts[4]["key"], "human:tester")
    with pytest.raises(Refused, match="3 helpers work in Bachelor Thesis already"):
        spaces_work.send(proj, sp["id"], ts[5]["key"], "human:tester")
    assert hold(proj, sp, ts[5]["key"])["held"] == [ts[5]["key"]]  # the lead holding more adds no place


def test_space_limit_is_a_setting(proj, run, sent):
    assert config.space_max_helpers(proj) == 3
    ok(run, "config", "set", "spaces.max_helpers", "1")
    assert config.space_max_helpers(proj) == 1
    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    hold(proj, sp, a["key"])
    with pytest.raises(Refused, match="1 helper works in"):
        spaces_work.send(proj, sp["id"], b["key"], "human:tester")
    assert "from 1 to 10" in refused(run, "config", "set", "spaces.max_helpers", "0")


def test_workspace_limit_wins_with_a_plain_refusal(proj, sent, monkeypatch):
    sp = space(proj)
    a = tk(proj, sp, "A")
    monkeypatch.setattr(runs_live, "_full", lambda root: 2)
    with pytest.raises(Refused, match="2 helpers are working at once in this workspace"):
        spaces_work.send(proj, sp["id"], a["key"], "human:tester")
    with pytest.raises(Refused, match="2 helpers are working at once"):
        hold(proj, sp, a["key"])
    assert sent == [] and runs.read(proj, a["id"]) is None


def test_a_finished_space_sends_nobody(proj, sent):
    sp = space(proj)
    a = tk(proj, sp, "A")
    spaces.finish(proj, sp["id"], "human:tester")
    with pytest.raises(Refused, match="is finished"):
        spaces_work.send(proj, sp["id"], a["key"], "human:tester")
    with pytest.raises(Refused, match="is finished"):
        hold(proj, sp, a["key"])


# ---- races ------------------------------------------------------------------------------------------------


def _together(*fns):
    """Run the callables at the same moment in threads; returns their results or exceptions."""
    out: list = [None] * len(fns)
    go = threading.Barrier(len(fns))

    def call(i, fn):
        go.wait()
        try:
            out[i] = fn()
        except BaseException as e:  # noqa: BLE001
            out[i] = e

    th = [threading.Thread(target=call, args=(i, f)) for i, f in enumerate(fns)]
    for t in th:
        t.start()
    for t in th:
        t.join(30)
    return out


@pytest.mark.parametrize("rounds", range(5))
def test_race_lead_hold_against_a_sent_helper_one_wins(proj, sent, rounds):
    sp = space(proj)
    a = tk(proj, sp, "A")
    r_hold, r_send = _together(
        lambda: spaces_work.hold(proj, sp["id"], [a["key"]], LEAD, "claude", claimant=ME),
        lambda: spaces_work.send(proj, sp["id"], a["key"], "human:tester"),
    )
    rec = runs.read(proj, a["id"])
    lead_won = bool(r_hold["held"])
    send_won = isinstance(r_send, dict)
    assert lead_won != send_won  # exactly one holds the ticket
    if lead_won:
        assert runs.lead_of(rec) == sp["id"] and isinstance(r_send, Refused) and sent == []
    else:
        assert runs.lead_of(rec) is None and r_hold["refused"] and len(sent) == 1
    assert len(list((runs.run_dir(proj) / "tickets").glob("t_*.json"))) == 1  # no record of the loser


# The run lock is one per process (a lock file with the process's token), so the races below the space lock
# run in separate processes, as a lead session and a helper's start really do.
_WORKER = """
import json, os, sys, time
from pathlib import Path
from orch import runs
root, go, what = Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3])
while not go.exists():
    time.sleep(0.002)
try:
    if what["do"] == "lead":
        me = (os.getppid(), runs.pid_started(os.getppid()))
        r = runs.claim(root, what["tid"], "agent:claude", "claude", "oneshot", hand=True, claimant=me,
                       lead=what["sid"])
        print(json.dumps({"won": r["run"]}))
    elif what["do"] == "helper":
        r = runs.claim(root, what["tid"], "human:tester", "claude", "oneshot", pid=os.getppid())
        print(json.dumps({"won": r["run"]}))
    elif what["do"] == "tend":
        print(json.dumps({"freed": runs.stale_hand_claim(root, what["tid"], what["at"])}))
    elif what["do"] == "renew":
        print(json.dumps({"renewed": runs.lead_renew(root, what["tid"], what["sid"])}))
except runs.Busy:
    print(json.dumps({"busy": True}))
"""


def _in_processes(proj, *jobs):
    """Start one process per job, let them go at the same moment, return what each printed."""
    import subprocess
    import sys

    go = proj / "go-now"
    ps = [
        subprocess.Popen(
            [sys.executable, "-c", _WORKER, str(proj), str(go), json.dumps(j)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for j in jobs
    ]  # fmt: skip
    time.sleep(0.5)  # every process is up and waiting
    go.write_text("go", encoding="utf-8")
    out = []
    for p in ps:
        so, se = p.communicate(timeout=60)
        assert p.returncode == 0, se
        out.append(json.loads(so.strip().splitlines()[-1]))
    go.unlink()
    return out


@pytest.mark.parametrize("rounds", range(3))
def test_race_lead_claim_against_a_helper_start_in_two_processes_one_wins(proj, rounds):
    """Below the space lock: the lead's claim and a helper's claim on one ticket, through runs.claim alone."""
    sp = space(proj)
    a = tk(proj, sp, "A")
    res = _in_processes(
        proj,
        {"do": "lead", "tid": a["id"], "sid": sp["id"]},
        {"do": "helper", "tid": a["id"]},
    )
    wins = [r["won"] for r in res if "won" in r]
    assert len(wins) == 1 and sum(1 for r in res if r.get("busy")) == 1
    rec = runs.read(proj, a["id"])
    assert rec["run"] == wins[0]
    assert (runs.lead_of(rec) == sp["id"]) == ("won" in res[0])


def test_race_two_sends_at_the_space_limit_only_one_passes(proj, sent):
    config.set_space_max_helpers(proj, "1")
    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    results = _together(
        lambda: spaces_work.send(proj, sp["id"], a["key"], "human:tester"),
        lambda: spaces_work.send(proj, sp["id"], b["key"], "human:tester"),
    )
    assert sum(isinstance(r, dict) for r in results) == 1
    assert sum(isinstance(r, Refused) for r in results) == 1
    assert spaces_work.helpers(proj, sp["id"])["count"] == 1


def test_race_renew_against_run_tend_never_brings_a_freed_claim_back(proj):
    sp = space(proj)
    a = tk(proj, sp, "A")
    hold(proj, sp, a["key"])
    later = time.time() + runs.lease_seconds() + 60  # past the lease, whichever comes first
    for _ in range(3):
        res = _in_processes(
            proj,
            {"do": "tend", "tid": a["id"], "at": later},
            {"do": "renew", "tid": a["id"], "sid": sp["id"]},
        )
        assert res[0]["freed"]  # tend frees it in either order
        assert runs.read(proj, a["id"]) is None  # and the heartbeat never wrote it back
        hold(proj, sp, a["key"])


def test_race_finish_against_lead_hold(proj):
    """The status hook (after the ticket lock) and a heartbeat at the same moment: the ticket ends free."""
    sp = space(proj)
    a = tk(proj, sp, "A")
    hold(proj, sp, a["key"])
    tickets.set_summary(proj, a["id"], "Wrote it.", LEAD)
    _together(
        lambda: tickets.set_status(proj, a["id"], "done", LEAD),
        lambda: spaces_work.hold(proj, sp["id"], [], LEAD, "claude", claimant=ME),
    )
    # threads share one process's run lock, so a heartbeat may land last here: run tend still frees it
    if runs.read(proj, a["id"]) is not None:
        assert "the ticket is finished" in runs.stale_hand_claim(proj, a["id"])
    assert runs.read(proj, a["id"]) is None


def test_hold_looks_at_every_ticket_first_and_refuses_review(proj, run):
    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    tickets.set_summary(proj, b["id"], "Wrote it.", LEAD)
    tickets.set_status(proj, b["id"], "done", LEAD)  # Review
    out = hold(proj, sp, a["key"], b["key"], "NOPE-999")
    assert out["held"] == [a["key"]]
    assert {x["ticket"] for x in out["refused"]} == {b["key"], "NOPE-999"}
    assert "in Review" in [x["why"] for x in out["refused"] if x["ticket"] == b["key"]][0]
    # nothing asked for was taken: the command says why and exits 2
    err = refused(run, "space", "hold", sp["id"], b["key"])
    assert "in Review" in err


# ---- the lead's own session and its stop (ORCH-4337) ----------------------------------------------------


def lead_session(proj, sp):
    """The lead's own session as runs.start(mode=live) claims it, with this process as its helper."""
    from orch import spacelead

    tid = spacelead.ensure(proj, sp["id"], "human:tester")
    return runs.claim(proj, tid, "human:tester", "claude", "live", pid=os.getpid())


def test_the_lead_session_and_its_holds_count_as_one_helper(proj, sent, monkeypatch):
    sp = space(proj)
    a, b, c = (tk(proj, sp, x) for x in ("A", "B", "C"))
    rec = lead_session(proj, sp)
    assert rec["lead"] == sp["id"] and not rec.get("hand") and runs.lead_of(rec) is None
    assert spaces_work.helpers(proj, sp["id"]) == {"lead": [], "session": True, "sent": [], "count": 1}
    config.set_space_max_helpers(proj, "1")
    assert hold(proj, sp, a["key"], b["key"])["held"] == [a["key"], b["key"]]  # its session holds the place
    h = spaces_work.helpers(proj, sp["id"])
    assert h["count"] == 1 and h["session"] and len(h["lead"]) == 2
    with pytest.raises(Refused, match="1 helper works in .*its lead counts as one"):
        spaces_work.send(proj, sp["id"], c["key"], "human:tester")
    # the workspace: the session counts in live_alive, its holds then not at all
    monkeypatch.setattr(runs_live, "live_alive", lambda root: [runs.read(root, rec["ticket"])])
    mine = [r for r in runs_live.helpers_alive(proj) if runs.lead_space(r) == sp["id"]]
    assert len(mine) == 1 and mine[0]["ticket"] == rec["ticket"]
    # a session that does not count (idle, waiting): its holds count once instead
    monkeypatch.setattr(runs_live, "live_alive", lambda root: [])
    assert len([r for r in runs_live.helpers_alive(proj) if runs.lead_space(r) == sp["id"]]) == 1
    # the session is never taken for a hold: releasing every hold leaves it alone
    assert sorted(spaces_work.release(proj, sp["id"], [], LEAD)) == sorted([a["key"], b["key"]])
    assert runs.read(proj, rec["ticket"])["run"] == rec["run"]


def test_stopping_the_lead_lets_its_tickets_go_at_once(proj, monkeypatch):
    from orch import spacelead

    sp = space(proj)
    a, b = tk(proj, sp, "A"), tk(proj, sp, "B")
    rec = lead_session(proj, sp)
    hold(proj, sp, a["key"], b["key"])
    stopped = []

    def stop(root, tid, hold=False):
        stopped.append(tid)
        runs.release(root, tid, runs.read(root, tid)["run"])
        return True

    monkeypatch.setattr(runs_live, "stop", stop)
    res = spacelead.stop(proj, sp["id"], "human:tester")
    assert res["stopped"] and stopped == [rec["ticket"]]
    assert sorted(res["released"]) == sorted([a["key"], b["key"]])
    for t in (a, b):
        assert not runs.snapshot(proj, t["id"]).held
    assert spaces_work.helpers(proj, sp["id"]) == {"lead": [], "session": False, "sent": [], "count": 0}
    # a lead that was not running still lets go of claims left behind
    hold(proj, sp, a["key"])
    assert spacelead.stop(proj, sp["id"], "human:tester")["released"] == [a["key"]]


@pytest.mark.parametrize("how", ["send", "run"])
def test_a_file_that_cannot_go_on_the_ticket_stays_on_the_space_and_is_said(proj, run, sent, tmp_path, how):
    """ORCH-5449: a Windows-1252 csv (Excel on Windows) was on neither the ticket nor the space afterwards."""
    sp = space(proj)
    good, bad = tmp_path / "notes.txt", tmp_path / "preise.csv"
    good.write_text("ok\n", encoding="utf-8")
    bad.write_bytes("Zürich;12\n".encode("cp1252"))
    spaces.todo(proj, sp["id"], "human:tester", text="Compare prices", files=[str(good), str(bad)])
    if how == "send":
        code, out, err = run("space", "send", sp["id"], "d1", *BY)
        assert code == 0, err
        assert "still on the to-do d1: preise.csv" in out
    else:
        row = ok(run, "space", "run", sp["id"], "d1")["items"][0]
        assert row["kept"] == ["preise.csv"]
    tid = sent[0][0]
    s = spaces.load(proj, sp["id"])
    [d] = s["todos"]
    assert d["files"] == ["preise.csv"] and "preise.csv" in d["note"] and "UTF-8" in d["note"]
    assert d["text"].startswith("Files left over from ") and s["order"] == [tid, "d1"]
    folder = spaces.files_dir(proj, sp["id"])
    assert (folder / "preise.csv").read_bytes() == bad.read_bytes()
    assert not (folder / "notes.txt").exists()
    assert (proj / ".orch" / "tickets" / tid / "artifacts" / "notes.txt").is_file()
    assert any("preise.csv" in h["text"] for h in tickets.load(proj, tid)["history"])
    runs.release(proj, tid)
    again = ok(run, "space", "send", sp["id"], "d1")["key"]  # sent again: still kept, one prefix
    [d] = spaces.load(proj, sp["id"])["todos"]
    assert d["files"] == ["preise.csv"] and d["text"] == f"Files left over from {again}: Compare prices"


def test_finishing_a_space_stops_its_lead(proj, monkeypatch):
    """ORCH-5449: the lead's session went on after Finish space."""
    sp = space(proj)
    a = tk(proj, sp, "A")
    rec = lead_session(proj, sp)
    hold(proj, sp, a["key"])
    stopped = []

    def stop(root, tid, hold=False):
        stopped.append((tid, hold))
        runs.release(root, tid, runs.read(root, tid)["run"])
        return True

    monkeypatch.setattr(runs_live, "stop", stop)
    spaces.finish(proj, sp["id"], "human:tester")
    assert stopped == [(rec["ticket"], True)]
    assert runs.read(proj, a["id"]) is None
