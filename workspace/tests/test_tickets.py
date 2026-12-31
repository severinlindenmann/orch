import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import CONTRACTS
from fakes import helper_on

from orch import runs, runs_live, tickets
from orch.errors import Refused


def read(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


def test_example_validates(validate):
    validate(json.loads((CONTRACTS / "review" / "ticket.example.json").read_text(encoding="utf-8")))


def test_new_is_valid_and_listed(proj, run, validate, new_ticket):
    tid = new_ticket("Rename field X")
    t = read(proj, tid)
    validate(t)
    assert tid.startswith("t_") and t["status"] == "open" and t["history"][0]["text"] == "Created"
    code, out, _ = run("ticket", "list")
    assert code == 0 and tid in out and "Rename field X" in out


def test_ids_are_random(proj, new_ticket):
    assert len({new_ticket() for _ in range(5)}) == 5


def test_unknown_fields_preserved(proj, run, validate, new_ticket):
    tid = new_ticket()
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["future"] = {"a": 1}
    t["checklist"].append({"id": "c1", "text": "x", "done": False, "evidence": [], "extra": "keep"})
    t["ext"] = {"other": {"k": "v"}}
    p.write_text(json.dumps(t), encoding="utf-8")
    assert run("log", tid, "hello")[0] == 0
    assert run("ticket", "status", tid, "active")[0] == 0
    assert run("check", "done", tid, "c1", "--evidence", '{"type":"note","ref":"ok"}')[0] == 0
    assert run("ext", "set", tid, "dashboard", '{"pinned":true}')[0] == 0
    t2 = read(proj, tid)
    validate(t2)
    assert t2["future"] == {"a": 1}
    assert t2["checklist"][0]["extra"] == "keep"
    assert t2["ext"]["other"] == {"k": "v"} and t2["ext"]["dashboard"] == {"pinned": True}


def test_no_temp_files_left(proj, new_ticket, run):
    tid = new_ticket()
    run("log", tid, "x")
    names = [p.name for p in (proj / ".orch" / "tickets").iterdir() if p.is_file()]
    assert names == [f"{tid}.json"]


def test_check_plain_number_is_the_task_at_that_place(proj, run, new_ticket):
    """ORCH-864: `check done <id> 1` is c1; a wrong number says tasks are named c1, c2, ... and the range."""
    tid = new_ticket()
    for step in ("one", "two"):
        assert run("check", "add", tid, step)[0] == 0
    code, _, _ = run("check", "done", tid, "2", "--note", "ran it")
    assert code == 0
    t = read(proj, tid)
    assert [c["done"] for c in t["checklist"]] == [False, True]
    code, _, err = run("check", "done", tid, "99", "--note", "ran it")
    assert code == 2 and "named c1, c2" in err and "c1..c2" in err


def test_check_done_needs_evidence(proj, run, new_ticket, validate):
    tid = new_ticket()
    assert run("check", "add", tid, "Implement")[0] == 0
    code, _, err = run("check", "done", tid, "c1")
    assert code == 2 and "evidence" in err
    code, _, err = run("check", "done", tid, "c1", "--evidence", '{"type":"bogus","ref":"x"}')
    assert code == 2
    assert read(proj, tid)["checklist"][0]["done"] is False
    code, out, _ = run(
        "check", "done", tid, "c1", "--evidence", '{"type":"command","ref":"pytest -q","text":"12 passed"}'
    )
    assert code == 0 and "pytest -q" in out
    t = read(proj, tid)
    validate(t)
    assert t["checklist"][0]["done"] and t["checklist"][0]["evidence"][0]["text"] == "12 passed"


def test_check_done_core_sets_evidence_by_and_at(proj, run, new_ticket):
    """#501: an agent cannot pick the time or author of its evidence (a far-future `at` stayed newest)."""
    tid = new_ticket()
    assert run("check", "add", tid, "Implement")[0] == 0
    ev = '{"type":"note","ref":"ran it","at":"2099-01-01T00:00:00Z","by":"human:owner"}'
    assert run("check", "done", tid, "c1", "--evidence", ev, "--by", "agent:generic")[0] == 0
    got = read(proj, tid)["checklist"][0]["evidence"][0]
    assert got["by"] == "agent:generic"
    assert not got["at"].startswith("2099")


def test_done_refused_when_checked_without_evidence(proj, run, new_ticket):
    tid = new_ticket()
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["checklist"].append({"id": "c1", "text": "x", "done": True, "evidence": []})
    p.write_text(json.dumps(t), encoding="utf-8")
    code, _, err = run("ticket", "status", tid, "done", "--by", "agent:generic")
    assert code == 2 and "c1" in err
    assert read(proj, tid)["status"] == "open"


def test_status_flow_and_history(proj, run, new_ticket, validate):
    tid = new_ticket()
    for s in ("active", "done"):
        assert run("ticket", "status", tid, s)[0] == 0
    t = read(proj, tid)
    validate(t)
    assert t["status"] == "done" and len(t["history"]) == 3
    with pytest.raises(SystemExit):
        run("ticket", "status", tid, "nonsense")


def test_superseded_by_lives_only_on_a_dropped_ticket(proj, run, new_ticket, validate):
    old, new = new_ticket(), new_ticket()
    key = read(proj, new).get("key") or new
    assert run("ticket", "status", old, "open", "--superseded-by", new)[0] == 2  # only with dropped
    assert run("ticket", "status", old, "dropped", "--superseded-by", old)[0] == 2  # not itself
    assert run("ticket", "status", old, "dropped", "--superseded-by", "t_nothere1")[0] == 2
    code, out, _ = run("ticket", "status", old, "dropped", "--superseded-by", key)
    assert code == 0 and "Superseded" in out
    t = read(proj, old)
    validate(t)
    assert t["status"] == "dropped" and t["superseded_by"] == new
    assert "Superseded by" in json.dumps(t["history"])
    assert "Replaced by:" in run("ticket", "show", old)[1]
    rev = t["revision"]
    assert run("ticket", "patch", old, "--if-revision", str(rev), '{"status": "open"}')[0] == 0
    assert "superseded_by" not in read(proj, old)  # any other status clears it
    rev += 1
    patch = json.dumps({"status": "dropped", "superseded_by": new})
    assert run("ticket", "patch", old, "--if-revision", str(rev), patch)[0] == 0
    assert read(proj, old)["superseded_by"] == new
    assert run("ticket", "patch", new, "--if-revision", "1", json.dumps({"superseded_by": old}))[0] == 2
    rev += 1
    assert run("ticket", "patch", old, "--if-revision", str(rev), '{"superseded_by": null}')[0] == 0
    t = read(proj, old)
    assert t["status"] == "dropped" and "superseded_by" not in t
    assert tickets.status_word(t) == "Won't do"


def test_log_actor(proj, run, new_ticket, monkeypatch):
    tid = new_ticket()
    run("log", tid, "by flag", "--by", "agent:codex")
    monkeypatch.setenv("CLAUDECODE", "1")
    run("log", tid, "by env")
    h = read(proj, tid)["history"]
    assert h[-2]["by"] == "agent:codex" and h[-1]["by"] == "agent:claude"
    monkeypatch.delenv("CLAUDECODE")
    run("log", tid, "human")
    assert read(proj, tid)["history"][-1]["by"].startswith("human:")


def test_bad_actor_refused(proj, run, new_ticket):
    tid = new_ticket()
    assert run("log", tid, "x", "--by", "robot")[0] == 2


def test_link_and_ext(proj, run, new_ticket, validate):
    tid = new_ticket()
    assert run("ref", "add", tid, "https://j/1", "--kind", "jira", "--title", "J-1")[0] == 0
    assert run("ref", "add", tid, "https://example.com", "--kind", "Bad Type")[0] == 2
    assert run("ext", "set", tid, "scheduler", '{"cron":"0 8 * * 1"}')[0] == 0
    assert run("ext", "set", tid, "scheduler", "not json")[0] == 2
    t = read(proj, tid)
    validate(t)
    assert t["refs"][0]["title"] == "J-1" and t["ext"]["scheduler"]["cron"] == "0 8 * * 1"


def test_ext_set_replace_drops_keys_left_out(proj, new_ticket, run):
    """ORCH-3598: ext set merges; --replace writes the whole block, so a swapped key stays gone."""
    tid = new_ticket()
    one, group = '{"cron":"0 8 * * 1","script":"a"}', '{"cron":"0 8 * * 1","group":{"a":"0 8 * * 1"}}'
    assert run("ext", "set", tid, "scheduler", one)[0] == 0
    assert run("ext", "set", tid, "scheduler", group)[0] == 0
    assert read(proj, tid)["ext"]["scheduler"]["script"] == "a"  # merged: the old key is still there
    assert run("ext", "set", tid, "scheduler", group, "--replace")[0] == 0
    assert read(proj, tid)["ext"]["scheduler"] == {"cron": "0 8 * * 1", "group": {"a": "0 8 * * 1"}}


def test_ask_answer(proj, run, new_ticket, validate):
    tid = new_ticket()
    code, _, _ = run(
        "ask", tid, "DATE or TIMESTAMP?", "--option", "DATE", "--option", "TIMESTAMP", "--recommend", "DATE"
    )
    assert code == 0
    t = read(proj, tid)
    validate(t)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "question", "ref": "q1"}
    assert t["questions"][0]["recommended"] == "DATE"
    assert run("answer", tid, "q1", "TIMESTAMP", "--by", "human:Severin", "--via", "phone")[0] == 0
    t = read(proj, tid)
    validate(t)
    q = t["questions"][0]
    assert (q["answer"], q["answered_by"], q["via"]) == ("TIMESTAMP", "human:Severin", "phone")
    assert t["status"] == "ready" and t["waiting_on"] is None  # answered, no agent runs: Ready, not Working
    assert run("answer", tid, "q1", "DATE")[0] == 2


def test_ask_recommend_must_be_option(proj, run, new_ticket):
    tid = new_ticket()
    assert run("ask", tid, "q?", "--option", "A", "--recommend", "B")[0] == 2


def test_wait_until_without_a_zone_is_local_time_and_the_reply_says_so(proj, run, new_ticket, monkeypatch):
    import time

    if not hasattr(time, "tzset"):
        pytest.skip("needs a POSIX TZ")
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        tid = new_ticket()
        code, out, _ = run("wait", tid, "--until", "2030-11-20 08:00")
        assert code == 0
        assert read(proj, tid)["waiting_on"]["until"] == "2030-11-20T07:00:00Z"
        assert "until Wed 20 Nov 2030 08:00 (local time)" in out
    finally:
        monkeypatch.undo()
        time.tzset()


def test_wait_until_and_on(proj, run, new_ticket, validate):
    tid = new_ticket()
    assert run("wait", tid, "--until", "2030-11-05T08:00:00+01:00")[0] == 0
    t = read(proj, tid)
    validate(t)
    assert t["status"] == "waiting"
    assert t["waiting_on"] == {"kind": "time", "until": "2030-11-05T07:00:00Z"}
    assert "wake_at" not in t and "type" not in t
    for on, want in (
        ("ticket:t_other1", {"kind": "ticket", "ref": "t_other1"}),
        ("question:q1", {"kind": "question", "ref": "q1"}),
        ("external:wh_1", {"kind": "external", "ref": "wh_1"}),
    ):
        assert run("ticket", "wait", tid, "--on", on)[0] == 0
        t = read(proj, tid)
        validate(t)
        got = {k: v for k, v in t["waiting_on"].items() if k != "at"}  # ORCH-4060: when it was set
        assert got == ({**want, "on": "review"} if want["kind"] == "ticket" else want)
        assert t["status"] == "waiting"
    assert run("wait", tid, "--until", "garbage")[0] == 2
    assert run("wait", tid, "--on", "nokind:x")[0] == 2
    assert run("wait", tid, "--on", "time:2026-11-05T08:00:00Z")[0] == 2  # a time is --until
    assert run("wait", tid, "--on", "webhook:wh_1")[0] == 2  # old kinds are gone
    assert run("wait", tid)[0] == 2
    assert run("wait", tid, "--clear")[0] == 0
    t = read(proj, tid)
    assert t["waiting_on"] is None and t["status"] == "ready"  # ORCH-4047: back to the dispatcher


def test_wait_clear_hands_back_to_dispatcher_unless_a_helper_runs(proj, run, new_ticket, monkeypatch):
    """ORCH-4047: after `orch wait --clear` a ticket with no run is To do (the dispatcher starts it), not
    Working with no helper; while a helper still runs on it, it stays Working."""

    tid = new_ticket()
    assert run("wait", tid, "--on", "external:Monitor")[0] == 0
    assert run("wait", tid, "--clear")[0] == 0
    t = read(proj, tid)
    assert t["waiting_on"] is None and t["status"] == "ready"
    helper_on(monkeypatch, lambda root, key: True)
    assert run("wait", tid, "--on", "external:Monitor")[0] == 0
    assert run("wait", tid, "--clear")[0] == 0
    assert read(proj, tid)["status"] == "active"


def test_core_ticket_has_no_type_or_recurring(proj, run, validate):
    with pytest.raises(SystemExit):
        run("ticket", "new", "Weekly", "--recurring", "0 7 * * 1")
    code, out, _ = run("ticket", "new", "Plain", "--json")
    t = json.loads(out)
    validate(t)
    assert "type" not in t and "wake_at" not in t and t["revision"] == 1


def test_revision_goes_up_on_every_write(proj, run, new_ticket):
    tid = new_ticket()
    assert read(proj, tid)["revision"] == 1
    run("log", tid, "x")
    run("ticket", "status", tid, "active")
    assert read(proj, tid)["revision"] == 3


def test_patch_with_revision_check(proj, run, new_ticket, validate):
    tid = new_ticket()
    code, out, _ = run("ticket", "patch", tid, "--if-revision", "1", '{"title": "Renamed"}', "--json")
    assert code == 0 and json.loads(out)["revision"] == 2
    validate(read(proj, tid))
    code, out, err = run("ticket", "patch", tid, "--if-revision", "1", '{"title": "Late"}', "--json")
    assert code == 2 and "revision" in json.loads(out) and "Refused:" in err
    assert read(proj, tid)["title"] == "Renamed"
    w = '{"status": "waiting", "waiting_on": {"kind": "time", "until": "2030-01-01T00:00:00Z"}}'
    assert run("ticket", "patch", tid, "--if-revision", "2", w)[0] == 0
    t = read(proj, tid)
    validate(t)
    assert t["status"] == "waiting" and t["waiting_on"]["kind"] == "time"
    assert run("ticket", "patch", tid, "--if-revision", "3", '{"status": "active"}')[0] == 0
    assert read(proj, tid)["waiting_on"] is None


def test_patch_only_allowed_fields(proj, run, new_ticket):
    tid = new_ticket()
    for bad in ('{"id": "t_x"}', '{"history": []}', '{"revision": 9}', '{"ext": {}}', "[]", "{}", "nope"):
        assert run("ticket", "patch", tid, "--if-revision", "1", bad)[0] == 2, bad
    assert run("ticket", "patch", tid, "--if-revision", "1", '{"status": "bogus"}')[0] == 2
    assert run("ticket", "patch", tid, "--if-revision", "1", '{"waiting_on": {"kind": "time"}}')[0] == 2
    assert run("ticket", "patch", tid, "--if-revision", "1", '{"waiting_on": {"kind": "ticket"}}')[0] == 2
    assert read(proj, tid)["revision"] == 1
    run("check", "add", tid, "step")
    assert (
        run("ticket", "patch", tid, "--if-revision", "2", '{"status": "done"}', "--by", "agent:generic")[0]
        == 2
    )  # same rule as status


def test_concurrent_write_is_refused_not_lost(proj, new_ticket):
    from orch import tickets

    tid = new_ticket()
    a = tickets.load(proj, tid)
    b = tickets.load(proj, tid)
    a["title"] = "A"
    tickets.save(proj, a)
    b["title"] = "B"
    with pytest.raises(Refused):
        tickets.save(proj, b)
    assert tickets.load(proj, tid)["title"] == "A"


def test_stale_lock_does_not_block(proj, run, new_ticket):
    import time

    tid = new_ticket()
    lock = proj / ".orch" / "tickets" / f".lock-{tid}"
    lock.write_text("", encoding="utf-8")
    # days old, not "stat - 120 s": at the fake clock (scripts/at-clock.sh) a stat can come back real or moved
    # back by up to a day, and 120 s before a real stamp then reads as the future
    old = time.time() - 3 * 86400
    os.utime(lock, (old, old))
    assert run("log", tid, "x")[0] == 0 and not lock.exists()


def test_crash_mid_write_keeps_the_old_ticket_file(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    before = p.read_bytes()
    t = tickets.load(proj, tid)
    t["title"] = "New"

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(tickets.json, "dump", boom)
    with pytest.raises(OSError):
        tickets.save(proj, t)
    assert p.read_bytes() == before
    assert not list(p.parent.glob(".tmp-*"))


def test_two_writers_on_one_ticket_do_not_corrupt_it(proj, new_ticket):
    import threading

    tid = new_ticket()
    errors = []

    def add(n):
        try:
            tickets.check_add(proj, tid, f"step {n}", "human:tester")
        except Refused as e:
            errors.append(e)

    threads = [threading.Thread(target=add, args=(n,)) for n in range(6)]
    [x.start() for x in threads]
    [x.join() for x in threads]
    t = read(proj, tid)
    assert len(t["checklist"]) + len(errors) == 6 and len(t["checklist"]) >= 1
    assert not list((proj / ".orch" / "tickets").glob(".tmp-*"))


_MIXED_WRITER = """
import json, sys, time
from pathlib import Path
from orch import tickets
root, tid, me, go = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])
while not go.exists():
    time.sleep(0.005)
for i in range(5):
    _, item = tickets.check_add(root, tid, f"{me} step {i}", "agent:x")
    tickets.note_history(root, tid, "agent:x", f"{me} log {i}")
    ev = json.dumps({"type": "note", "ref": f"{me} saw {i}"})
    tickets.check_done(root, tid, item["id"], [ev], "agent:x")
"""


def test_two_processes_mixing_check_evidence_history_lose_nothing(
    proj, subprocess_home, new_ticket, child_trust
):
    """R8.2: two processes editing one ticket at once (checklist add, evidence, history) both fully land."""
    tid = new_ticket()
    base = read(proj, tid)["revision"]
    go = proj / "go"
    kids = [
        subprocess.Popen(
            [sys.executable, "-c", _MIXED_WRITER, str(proj), tid, me, str(go)],
            cwd=proj,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for me in ("A", "B")
    ]
    go.write_text("", encoding="utf-8")  # both start together
    outs = [k.communicate(timeout=120) for k in kids]
    assert [k.returncode for k in kids] == [0, 0], outs
    t = read(proj, tid)
    assert t["revision"] == base + 2 * 5 * 3
    steps = {c["text"]: c for c in t["checklist"]}
    want = {f"{me} step {i}" for me in "AB" for i in range(5)}
    assert set(steps) == want and len(t["checklist"]) == 10
    assert all(c["done"] and c["evidence"] for c in steps.values())
    texts = [h["text"] for h in t["history"]]
    assert all(f"{me} log {i}" in texts for me in "AB" for i in range(5))
    assert len({c["id"] for c in t["checklist"]}) == 10


_KILLED_WRITER = """
import sys, time
from pathlib import Path
from orch import tickets
root, tid, ready = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
real = tickets.procs.replace
def stuck(src, dst):
    if str(dst).endswith(tid + ".json"):  # the new ticket file is written, the swap never happens
        ready.write_text("", encoding="utf-8")
        time.sleep(120)
    real(src, dst)
tickets.procs.replace = stuck
tickets.check_add(root, tid, "never lands", "agent:x")
"""


def test_writer_killed_mid_write_leaves_the_ticket_whole_and_free(proj, subprocess_home, new_ticket):
    """R8.2: a writer killed between writing its temp file and the swap leaves the old ticket whole, and the
    next write goes through at once (no 30 s "busy"), cleaning the dead writer's temp file."""
    tid = new_ticket()
    tickets.check_add(proj, tid, "first", "agent:x")
    d = proj / ".orch" / "tickets"
    before = (d / f"{tid}.json").read_text(encoding="utf-8")
    ready = proj / "ready"
    kid = subprocess.Popen(
        [sys.executable, "-c", _KILLED_WRITER, str(proj), tid, str(ready)],
        cwd=proj,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(600):
            if ready.exists() or kid.poll() is not None:
                break
            time.sleep(0.05)
        assert ready.exists(), kid.communicate()
        assert (d / f".lock-{tid}").exists() and list(d.glob(".tmp-*.json"))
    finally:
        kid.kill()  # SIGKILL / TerminateProcess: no cleanup runs
        kid.communicate()
    assert (d / f"{tid}.json").read_text(encoding="utf-8") == before  # not torn, not half-applied
    start = time.monotonic()
    tickets.check_add(proj, tid, "second", "agent:x")
    assert time.monotonic() - start < 3  # was refused "busy" after 5 s until the lock was 30 s old
    t = read(proj, tid)
    assert [c["text"] for c in t["checklist"]] == ["first", "second"]
    assert t["revision"] == json.loads(before)["revision"] + 1
    assert not (d / f".lock-{tid}").exists() and not list(d.glob(".tmp-*"))


def test_a_live_holders_lock_is_never_broken(proj, new_ticket):
    tid = new_ticket()
    lock = proj / ".orch" / "tickets" / f".lock-{tid}"
    lock.write_text(tickets.procs.own_token(), encoding="utf-8")  # this process: alive
    with pytest.raises(Refused, match="busy"):
        with tickets.locked(proj, tid, wait=0.3):
            pass
    assert lock.read_text(encoding="utf-8") == tickets.procs.own_token()


def test_a_nameless_lock_frees_in_seconds_not_half_a_minute(proj, run, new_ticket):
    """A writer killed between making its lock and naming itself leaves an empty lock."""
    tid = new_ticket()
    lock = proj / ".orch" / "tickets" / f".lock-{tid}"
    lock.write_text("", encoding="utf-8")
    with pytest.raises(Refused, match="busy"):  # just made: its writer is naming itself right now
        with tickets.locked(proj, tid, wait=0.3):
            pass
    # the clock the lock code reads, not the kernel's file time (they differ at a fake clock)
    old = time.time() - 10
    os.utime(lock, (old, old))
    assert run("log", tid, "x")[0] == 0 and not lock.exists()


def test_edit_and_show_json(proj, run, new_ticket):
    tid = new_ticket()
    assert run("ticket", "edit", tid, "--title", "New title")[0] == 0
    code, out, _ = run("ticket", "show", tid, "--json")
    assert json.loads(out)["title"] == "New title"
    code, out, _ = run("ticket", "show", tid)
    assert "Status: Backlog" in out


def test_missing_ticket_refused(proj, run):
    code, _, err = run("ticket", "show", "t_abcdef")
    assert code == 2 and "doesn't exist" in err
    assert run("ticket", "show", "nope")[0] == 2


def test_works_without_git(proj, new_ticket):
    assert not (Path(proj) / ".git").exists()
    new_ticket()


def test_answer_matches_options_case_insensitively_or_free_text(proj, run, new_ticket):
    tid = new_ticket()
    run("ask", tid, "Which day?", "--option", "Friday", "--option", "Monday")
    assert run("answer", tid, "q1", "monday")[0] == 0
    assert read(proj, tid)["questions"][0]["answer"] == "Monday"
    run("ask", tid, "Which day?", "--option", "Friday", "--option", "Monday")
    assert run("answer", tid, "q2", "next Tuesday please", "--via", "phone", "--by", "human:x")[0] == 0
    assert read(proj, tid)["questions"][1]["answer"] == "next Tuesday please"


def test_agent_cannot_answer_a_phone_question(proj, run, new_ticket):
    import json

    tid = new_ticket()
    run("ask", tid, "Which?", "--option", "A")
    d = proj / ".orch" / "secrets"
    d.mkdir(parents=True, exist_ok=True)
    sent = {"m1": {"ticket": tid, "question_id": "q1", "to": "phones"}}
    (d / "questions-sent.json").write_text(json.dumps(sent))
    assert run("answer", tid, "q1", "A", "--by", "agent:claude-code")[0] == 2
    assert read(proj, tid)["questions"][0]["answer"] is None


def test_done_refused_while_an_item_is_unchecked(proj, run, new_ticket):
    tid = new_ticket()
    assert run("check", "add", tid, "never done")[0] == 0
    code, _, err = run("ticket", "status", tid, "done", "--by", "agent:generic")
    assert code == 2 and "c1" in err and "not checked" in err
    assert read(proj, tid)["status"] == "open"
    assert run("ticket", "status", tid, "dropped")[0] == 0  # a dropped ticket is not affected


def test_new_with_ext_is_one_write_and_checked(proj, run, validate):
    code, out, _ = run(
        "ticket", "new", "Child", "--ext", 'foo={"occurrence":"t_x:1"}', "--ext", 'bar-1={"a":1}', "--json"
    )
    assert code == 0
    t = read(proj, json.loads(out)["id"])
    validate(t)
    assert t["ext"] == {"foo": {"occurrence": "t_x:1"}, "bar-1": {"a": 1}}
    assert t["history"][0]["text"] == "Created"


@pytest.mark.parametrize("bad", ["foo", "Foo={}", "foo=[1]", "foo=notjson"])
def test_new_with_bad_ext_makes_no_ticket(proj, run, bad):
    code, _, err = run("ticket", "new", "Nope", "--ext", bad)
    assert code == 2 and "ext" in err.lower()
    assert not list((proj / ".orch" / "tickets").glob("t_*.json"))


@pytest.mark.parametrize(
    "stored,shown",
    [
        ("Created", "Created"),
        ("Asked q1, waiting", "Asked a question"),
        ("Asked q1 on c2, waiting", "Asked q1 on c2, waiting"),
        ("Answered q1: Yes please", "Answered a question: Yes please"),
        ("Edited due, owner", "Changed the due date and owner"),
        (
            "Patched status, superseded_by (status open -> dropped)",
            "Changed the status and ticket that replaces it (now Won't do)",
        ),
        ("Edited title", "Changed the title"),
        ("Edited note, summary, due", "Changed the note, summary and due date"),
        ("Patched owner, status (status open -> active)", "Changed the owner and status (now Working)"),
        ("Status open -> done", "Moved to Done"),
        ("Status done -> open", "Moved to Backlog"),
        ("Added check c1", "Added a task"),
        ("Check c1 done", "Finished a task"),
        ("Set ext.focus", "Updated Focus settings"),
        ("Set ext.my-addon", "Updated My addon settings"),
        ("Removed ext.focus", "Removed Focus settings"),
        ("Removed ext.focus.a", "Removed Focus settings"),
        ("Something the agent wrote", "Something the agent wrote"),
    ],
)
def test_history_line_is_plain_words(stored, shown):
    assert tickets.history_line(stored) == shown


def test_history_line_names_the_task():
    checks = [{"id": "c1", "text": "Write the test"}]
    assert tickets.history_line("Added check c1", checks) == "Added a task: Write the test"
    assert tickets.history_line("Check c1 done", checks) == "Finished a task: Write the test"
    assert tickets.history_line("Check c9 done", checks) == "Finished a task"


def test_cli_shows_task_text_in_history_but_stores_machine_text(proj, run, new_ticket):
    tid = new_ticket()
    run("check", "add", tid, "Write the test")
    out = run("ticket", "show", tid)[1]
    assert "Added a task: Write the test" in out
    assert read(proj, tid)["history"][-1]["text"] == "Added check c1"


def test_cli_shows_plain_history_but_stores_the_machine_text(proj, run, new_ticket):
    tid = new_ticket()
    run("ticket", "edit", tid, "--due", "2026-12-01", "--owner", "Anna")
    out = run("ticket", "show", tid)[1]
    assert "Changed the due date and owner" in out and "Edited due, owner" not in out
    assert read(proj, tid)["history"][-1]["text"] == "Edited due, owner"
    code, out, _ = run("log", tid, "Edited by hand")
    assert code == 0 and "Edited by hand" in out


@pytest.mark.parametrize("method", ["set_status", "patch"])
@pytest.mark.parametrize("target", ["open", "ready"])
@pytest.mark.parametrize(
    "actor,env_agent,cleared",
    [
        ("human:me", None, True),
        ("agent:test", None, False),
        ("human:me", "codex", False),
    ],
)
def test_started_reset_only_by_person(
    proj, new_ticket, monkeypatch, method, target, actor, env_agent, cleared
):
    monkeypatch.setattr(tickets, "agent_tool", lambda: env_agent)
    tid = new_ticket()
    tickets.mark_working(proj, tid, "agent:test", "Test")
    if method == "set_status":
        result = tickets.set_status(proj, tid, target, actor)
    else:
        result = tickets.patch(
            proj, tid, tickets.load(proj, tid)["revision"], json.dumps({"status": target}), actor
        )
    assert ("started" not in result) if cleared else result["started"] is True


def test_started_guard_writes_once_without_history(proj, new_ticket):
    tid = new_ticket()
    tickets.set_status(proj, tid, "waiting", "human:me")
    before = tickets.load(proj, tid)
    tickets.mark_working(proj, tid, "agent:test", "Test")
    first = tickets.load(proj, tid)
    assert first["started"] is True
    assert first["status"] == "waiting"
    assert first["history"] == before["history"]
    tickets.mark_working(proj, tid, "agent:test", "Test")
    assert tickets.load(proj, tid) == first


def _t(items, done_when=None):
    t = {"checklist": items}
    if done_when:
        t["done_when"] = done_when
    return t


def _c(cid, done=True, types=("command",), **kw):
    return {"id": cid, "text": cid, "done": done, "evidence": [{"type": x, "ref": "r"} for x in types], **kw}


def test_proof_state_counts_line():
    ps = tickets.proof_state(_t([_c("c1"), _c("c2"), _c("c3", types=("note",))]))
    assert ps["per_item"] == {"c1": "passed", "c2": "passed", "c3": "note"}
    assert ps["line"] == "2 tasks with evidence · 1 note" and ps["uncovered"] == []


def test_proof_state_missing_and_empty():
    ps = tickets.proof_state(_t([_c("c1", done=False, types=())]))
    assert ps["per_item"] == {"c1": "missing"} and ps["line"] == "No evidence yet"
    assert tickets.proof_state(_t([]))["line"] == "No evidence yet"


def test_proof_state_failed_only_when_exit_recorded():
    ok = _c("c1")
    assert tickets.proof_state(_t([ok]))["per_item"]["c1"] == "passed"  # no exit = unknown, not failed
    bad = _c("c1")
    bad["evidence"][0]["exit"] = 1
    ps = tickets.proof_state(_t([bad, _c("c2")]))
    assert ps["per_item"]["c1"] == "failed" and ps["line"] == "1 task failed"
    zero = _c("c1")
    zero["evidence"][0]["exit"] = 0
    assert tickets.proof_state(_t([zero]))["per_item"]["c1"] == "passed"


def test_proof_state_real_coverage_count_and_level():
    dw = "A CSV download button on the invoice list; and it works on the phone"
    ps = tickets.proof_state(
        _t([_c("c1", covers='"A CSV download button on the invoice list"')], done_when=dw)
    )
    assert ps["uncovered"] == ["and it works on the phone"]
    assert ps["line"] == '1 part of "Done when" has no task' and ps["level"] == "warn"
    ps = tickets.proof_state(_t([_c("c1", covers="Alpha"), _c("c2")], done_when="Alpha; Beta; Gamma"))
    assert ps["uncovered"] == ["Beta", "Gamma"]
    ps = tickets.proof_state(_t([_c("c1")], done_when="One.\nTwo; Three"))
    assert ps["line"] == '3 parts of "Done when" have no task'
    ps = tickets.proof_state(
        _t(
            [_c("c1", covers="one"), _c("c2", covers="two"), _c("c3", covers="three")],
            done_when="One.\nTwo; Three",
        )
    )
    assert ps["uncovered"] == [] and ps["line"] == "3 tasks with evidence" and ps["level"] == "ok"
    assert tickets.proof_state(_t([_c("c1")]))["uncovered"] == []  # no done_when, nothing to cover


def test_proof_state_levels():
    assert tickets.proof_state(_t([]))["level"] == "note"
    assert tickets.proof_state(_t([_c("c1", types=("note",))]))["level"] == "note"
    bad = _c("c1")
    bad["evidence"][0]["exit"] = 2
    assert tickets.proof_state(_t([bad]))["level"] == "fail"
    assert tickets.proof_state(_t([_c("c1", done=False, types=())]))["per_item"]["c1"] == "missing"
    stale = _c("c1")
    stale["evidence"][0]["stale"] = True  # a stored flag is never trusted
    assert tickets.proof_state(_t([stale]))["per_item"]["c1"] == "passed"


@pytest.fixture
def stopped(monkeypatch):
    """runs_live.stop's real work (kill the agent, tmux) faked: records the ticket ids it closed."""
    got = []
    monkeypatch.setattr(runs_live, "_close", lambda root, rec, interrupt: got.append(rec["ticket"]))
    monkeypatch.setattr(runs_live, "start_waiting", lambda root: None)
    return got


@pytest.fixture
def outside_pid():
    """A live process outside this test's own process tree (a child is never an ancestor): a run's pid."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield child.pid
    child.kill()
    child.wait()


def _files(proj):
    """Every stored file under .orch (tickets, history, verdict and won't-do ledgers), lock files aside."""
    base = proj / ".orch"
    return {
        str(p.relative_to(base)): p.read_bytes()
        for p in sorted(base.rglob("*"))
        if p.is_file() and "lock" not in p.name and "diag" not in p.relative_to(base).parts  # the debug log
    }


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_closed_by_a_person_stops_the_live_run_and_refuses_agent_checks(
    proj, new_ticket, stopped, outside_pid, status
):
    """#542: a person closes the ticket: its live run is stopped, and the agent can no longer write checks."""
    tid = new_ticket()
    tickets.check_add(proj, tid, "first step", "agent:claude")
    runs.claim(proj, tid, "human:t", "claude", "live", pid=outside_pid)
    tickets.set_status(proj, tid, status, "human:t")
    assert stopped == [tid]
    assert runs.read(proj, tid)["stop_requested"]
    before = tickets.load(proj, tid)
    for write in (
        lambda: tickets.check_add(proj, tid, "late step", "agent:claude"),
        lambda: tickets.check_done(proj, tid, "c1", ['{"type":"note","ref":"ran it"}'], "agent:claude"),
        lambda: tickets.check_edit(proj, tid, "c1", "renamed", "agent:claude"),
        lambda: tickets.check_record(proj, tid, "c1", "pytest -q", 0, None, "agent:claude"),
        lambda: tickets.check_start(proj, tid, "c1", "agent:claude"),
        lambda: tickets.check_remove(proj, tid, "c1", "agent:claude"),
    ):
        with pytest.raises(Refused, match="This ticket is closed, so the helper can't change it."):
            write()
    assert tickets.load(proj, tid) == before
    item = tickets.check_add(proj, tid, "a person's note", "human:t")[1]  # a person still can
    assert tickets.load(proj, tid)["checklist"][-1]["id"] == item["id"]


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_closed_ticket_refuses_every_agent_op_and_leaves_everything_untouched(proj, new_ticket, status):
    """#542, ONE guard in apply_op: no op an agent can call changes a closed ticket (stop, won't do, proof,
    log, ref, patch of several fields, re-opening); the ticket, its history and the ledgers stay as they
    were."""
    tid = new_ticket()
    tickets.check_add(proj, tid, "first step", "human:t")
    tickets.check_add(proj, tid, "second step", "human:t")
    tickets.check_start(proj, tid, "c1", "human:t")
    tickets.set_status(proj, tid, status, "human:t")
    before, files = tickets.load(proj, tid), _files(proj)
    rev = before["revision"]
    for write in (
        lambda: tickets.check_stop(proj, tid, "c1", "agent:claude"),
        lambda: tickets.check_wont_do(proj, tid, "c2", "agent:claude", "not needed"),
        lambda: tickets.check_done(proj, tid, "c2", ['{"type":"note","ref":"ran it"}'], "agent:claude"),
        lambda: tickets.check_reopen(proj, tid, "c1", "agent:claude"),
        lambda: tickets.check_move(proj, tid, "c1", "c2", "agent:claude"),
        lambda: tickets.log(proj, tid, "late line", "agent:claude"),
        lambda: tickets.ref_add(proj, tid, "https://example.com/x", "agent:claude"),
        lambda: tickets.patch(proj, tid, rev, '{"title": "New", "note": "late"}', "agent:claude"),
        lambda: tickets.edit(proj, tid, "Renamed", "agent:claude"),
        lambda: tickets.set_summary(proj, tid, "late summary", "agent:claude"),
        lambda: tickets.ask(proj, tid, "Go on?", [], None, "agent:claude"),
        lambda: tickets.wait(proj, tid, None, "external:x", "agent:claude"),
    ):
        with pytest.raises(Refused):
            write()
    assert tickets.load(proj, tid) == before and _files(proj) == files


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_an_agent_cannot_reopen_a_closed_ticket_a_person_can(proj, new_ticket, monkeypatch, status):
    tid = new_ticket()
    tickets.set_status(proj, tid, status, "human:t")
    before, files = tickets.load(proj, tid), _files(proj)
    for write in (
        lambda: tickets.set_status(proj, tid, "ready", "agent:claude"),
        lambda: tickets.set_status(proj, tid, "review", "agent:claude"),
        lambda: tickets.patch(proj, tid, before["revision"], '{"status": "active"}', "agent:claude"),
    ):
        with pytest.raises(Refused, match="This ticket is closed, so the helper can't change it."):
            write()
    assert tickets.load(proj, tid) == before and _files(proj) == files
    monkeypatch.setenv("ORCH_AGENT", "claude")  # inside an agent run a person's name is not a person
    with pytest.raises(Refused, match="This ticket is closed, so the helper can't change it."):
        tickets.set_status(proj, tid, "ready", "human:t")
    with pytest.raises(Refused, match="This ticket is closed, so the helper can't change it."):
        tickets.log(proj, tid, "late line", "human:t")
    assert _files(proj) == files
    monkeypatch.delenv("ORCH_AGENT")
    assert tickets.set_status(proj, tid, "ready", "human:t")["status"] == "ready"  # a person re-opens it
    assert tickets.check_add(proj, tid, "more work", "agent:claude")[1]["id"] == "c1"  # open again: allowed


def test_an_active_addon_keeps_up_a_done_ticket_with_its_own_data(proj, new_ticket, monkeypatch):
    """A repeat survives Done (#194): the add-on that owns a ticket's ext block (agent:<add-on>) still records
    its last run, writes its history line and opens the ticket again for the next run. A helper, the add-on
    from inside a helper run, an add-on that is off, a dropped ticket or a ticket without its data: no."""
    from orch import addons

    monkeypatch.setattr(addons, "active", lambda root: {"rep": {}})
    msg = "This ticket is closed, so the helper can't change it."
    rep = new_ticket()
    tickets.ext_set(proj, rep, "rep", '{"every": "15 min"}', "human:t")
    tickets.set_status(proj, rep, "done", "human:t")
    tickets.ext_set(proj, rep, "rep", '{"last_run": "2026-11-16T19:30:00Z"}', "agent:rep")
    tickets.log(proj, rep, "Opened again for the next run of this repeat.", "agent:rep")
    assert tickets.load(proj, rep)["ext"]["rep"] == {"every": "15 min", "last_run": "2026-11-16T19:30:00Z"}
    for actor in ("agent:claude", "agent:other"):  # a helper or another add-on still cannot touch it
        with pytest.raises(Refused, match=msg):
            tickets.ext_set(proj, rep, "rep", '{"last_run": "x"}', actor)
    monkeypatch.setenv("ORCH_AGENT", "claude")  # a helper run cannot pass for the add-on
    with pytest.raises(Refused, match=msg):
        tickets.set_status(proj, rep, "open", "agent:rep")
    monkeypatch.delenv("ORCH_AGENT")
    monkeypatch.setattr(addons, "active", lambda root: {})  # the add-on is off here
    with pytest.raises(Refused, match=msg):
        tickets.set_status(proj, rep, "open", "agent:rep")
    monkeypatch.setattr(addons, "active", lambda root: {"rep": {}})
    assert tickets.set_status(proj, rep, "open", "agent:rep")["status"] == "open"

    plain = new_ticket()  # none of its data: closed stays closed for the add-on too
    tickets.set_status(proj, plain, "done", "human:t")
    with pytest.raises(Refused, match=msg):
        tickets.set_status(proj, plain, "open", "agent:rep")
    off = new_ticket()  # a dropped ticket is not planned any more
    tickets.ext_set(proj, off, "rep", '{"every": "15 min"}', "human:t")
    tickets.set_status(proj, off, "dropped", "human:t")
    with pytest.raises(Refused, match=msg):
        tickets.set_status(proj, off, "open", "agent:rep")


def test_closed_without_a_live_run_or_from_inside_its_own_run_stops_nothing(
    proj, new_ticket, stopped, monkeypatch, outside_pid
):
    tid = new_ticket()
    tickets.set_status(proj, tid, "dropped", "human:t")
    assert stopped == []  # no run: nothing to stop
    other = new_ticket()
    runs.claim(proj, other, "human:t", "claude", "live", pid=outside_pid)
    monkeypatch.setenv("ORCH_TICKET", other)  # the command runs inside that ticket's own run
    tickets.set_status(proj, other, "dropped", "human:t")
    assert stopped == [] and not runs.read(proj, other)["stop_requested"]
    monkeypatch.delenv("ORCH_TICKET")
    once = new_ticket()
    runs.claim(proj, once, "human:t", "claude", "oneshot", pid=outside_pid)
    tickets.set_status(proj, once, "dropped", "human:t")
    assert stopped == []  # a one-shot run ends by itself (its copy waits for it)


@pytest.mark.skipif(
    os.name == "nt", reason="the process-tree reader of record_hook has no Windows version yet (#547)"
)
def test_closed_from_inside_the_runs_process_tree_stops_nothing(proj, new_ticket, stopped):
    """No ORCH_TICKET, but this process is the run's own (its pid is an ancestor): not stopped from within."""
    tid = new_ticket()
    runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    tickets.set_status(proj, tid, "dropped", "human:t")
    assert stopped == [] and not runs.read(proj, tid)["stop_requested"]


def test_closed_by_an_agent_stops_no_run(proj, new_ticket, stopped, outside_pid):
    """An agent closing a ticket never stops that ticket's run (its writes are refused instead)."""
    tid = new_ticket()
    runs.claim(proj, tid, "human:t", "claude", "live", pid=outside_pid)
    tickets.set_status(proj, tid, "dropped", "agent:other")
    assert tickets.load(proj, tid)["status"] == "dropped"
    assert stopped == [] and not runs.read(proj, tid)["stop_requested"]


def test_stop_closed_stops_nothing_when_the_ticket_was_reopened(proj, new_ticket, stopped, outside_pid):
    tid = new_ticket()
    runs.claim(proj, tid, "human:t", "claude", "live", pid=outside_pid)
    tickets.set_status(proj, tid, "dropped", "human:t")
    assert stopped == [tid]
    tickets.set_status(proj, tid, "ready", "human:t")  # re-opened before the (late) stop came
    runs.release(proj, tid, runs.read(proj, tid)["run"])
    runs.claim(proj, tid, "human:t", "claude", "live", pid=outside_pid)
    assert runs_live.stop_closed(proj, tid, "human:t") is False
    assert stopped == [tid] and not runs.read(proj, tid)["stop_requested"]


def test_closed_the_copy_goes_even_when_stopping_the_run_fails_and_the_reverse(proj, new_ticket, monkeypatch):
    from orch import worktrees

    gone = []

    def boom(*a):
        raise RuntimeError("stop failed")

    monkeypatch.setattr(runs_live, "stop_closed", boom)
    monkeypatch.setattr(worktrees, "on_closed", lambda root, tid: gone.append(tid))
    tid = new_ticket()
    assert tickets.set_status(proj, tid, "dropped", "human:t")["status"] == "dropped"
    assert gone == [tid]
    stops = []
    monkeypatch.setattr(runs_live, "stop_closed", lambda root, tid, by: stops.append((tid, by)))
    monkeypatch.setattr(worktrees, "on_closed", boom)
    other = new_ticket()
    assert tickets.set_status(proj, other, "done", "human:t")["status"] == "done"
    assert stops == [(other, "human:t")]


def test_closed_ticket_agent_check_open_ticket_still_allowed(proj, new_ticket):
    tid = new_ticket()
    tickets.set_status(proj, tid, "review", "human:t")  # Review is not closed
    assert tickets.check_add(proj, tid, "more work", "agent:claude")[1]["id"] == "c1"


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_closed_ticket_refuses_agent_ext_attach_and_attach_file_before_writing(proj, new_ticket, status):
    """#542: ext set/unset, attach, attach file take the real actor; a closed ticket refuses an agent before
    anything is written (no file copied), the ticket and the disk stay as they were; a person can."""
    tid = new_ticket()
    tickets.ext_set(proj, tid, "demo", '{"a": 1, "b": 2}', "human:t")
    (proj / "proof.txt").write_text("proof\n")
    tickets.set_status(proj, tid, status, "human:t")
    before, files = tickets.load(proj, tid), _files(proj)
    msg = "This ticket is closed, so the helper can't change it."
    for write in (
        lambda: tickets.ext_set(proj, tid, "demo", '{"a": 9}', "agent:claude"),
        lambda: tickets.ext_unset(proj, tid, "demo.a", "agent:claude"),
        lambda: tickets.ext_unset(proj, tid, "demo", "agent:claude"),
        lambda: tickets.attach(proj, tid, "note.md", b"late", "agent:claude"),
        lambda: tickets.attach_file(proj, tid, str(proj / "proof.txt"), None, None, by="agent:claude"),
    ):
        with pytest.raises(Refused, match=msg):
            write()
    assert tickets.load(proj, tid) == before and _files(proj) == files
    tickets.ext_set(proj, tid, "demo", '{"a": 9}', "human:t")  # a person can
    assert tickets.attach(proj, tid, "note.md", b"by a person", "human:t")["name"] == "note.md"
    assert tickets.attach_file(proj, tid, str(proj / "proof.txt"), None, None, by="human:t")
    tickets.ext_unset(proj, tid, "demo.a", "human:t")


REPEAT_SCHEMA = {
    "properties": {
        "recurring": {"type": "boolean", "x-orch-off": False},
        "paused": {"type": "boolean", "x-orch-off": True},
    }
}
OFF = {"recurring": False, "paused": True}


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_closed_ticket_lets_an_agent_switch_a_repeat_off_and_nothing_else(proj, new_ticket, status):
    """#2051: `orch automation repeat <t> --off` and `act off|delete` from a helper on a closed ticket:
    switching
    the repeat off (recurring false, paused true, removing it or its next start) goes through; switching it on
    or changing anything else stays refused."""
    tid = new_ticket()
    rep = {"recurring": True, "cron": "0 * * * *", "next_run": "2026-11-20T17:00:00Z", "each_run": True}
    tickets.ext_set(proj, tid, "automation", json.dumps(rep), "human:t", schema=REPEAT_SCHEMA)
    tickets.ext_set(proj, tid, "demo", '{"a": 1}', "human:t")
    tickets.set_status(proj, tid, status, "human:t")
    msg = "This ticket is closed, so the helper can't change it."
    for write in (
        lambda: tickets.ext_set(
            proj, tid, "automation", '{"cron": "*/5 * * * *"}', "agent:claude", schema=REPEAT_SCHEMA
        ),
        lambda: tickets.ext_set(
            proj, tid, "automation", '{"recurring": false, "agent": "x"}', "agent:claude"
        ),
        lambda: tickets.ext_set(
            proj, tid, "automation", '{"paused": false}', "agent:automation", schema=REPEAT_SCHEMA
        ),
        lambda: tickets.ext_set(proj, tid, "demo", '{"paused": true}', "agent:claude"),
        lambda: tickets.ext_unset(proj, tid, "automation.cron", "agent:claude", schema=REPEAT_SCHEMA),
        lambda: tickets.ext_unset(proj, tid, "demo", "agent:claude"),
    ):
        with pytest.raises(Refused, match=msg):
            write()
    off = {**rep, "recurring": False}
    tickets.ext_set(proj, tid, "automation", json.dumps(off), "agent:automation", schema=REPEAT_SCHEMA)
    tickets.ext_set(proj, tid, "automation", '{"paused": true}', "agent:claude", schema=REPEAT_SCHEMA)
    tickets.ext_set(
        proj, tid, "automation", '{"paused": true}', "agent:claude", schema=REPEAT_SCHEMA
    )  # already off: fine
    assert tickets.load(proj, tid)["ext"]["automation"]["recurring"] is False
    tickets.ext_unset(proj, tid, "automation.next_run", "agent:claude", schema=REPEAT_SCHEMA)
    assert "next_run" not in tickets.load(proj, tid)["ext"]["automation"]
    other = new_ticket()  # a repeat that is not paused: its whole block may go
    tickets.ext_set(proj, other, "automation", json.dumps(rep), "human:t", schema=REPEAT_SCHEMA)
    tickets.set_status(proj, other, status, "human:t")
    tickets.ext_unset(proj, other, "automation", "agent:automation", schema=REPEAT_SCHEMA)
    t = tickets.load(proj, other)
    assert "automation" not in t.get("ext", {}) and t["status"] == status


def test_a_runs_own_notes_make_no_history_line(proj, new_ticket):
    """ORCH-5040: fields an add-on schema marks x-orch-bookkeeping make no history line; every other
    change, the same write without that mark or by anyone else, still writes one."""
    contract = CONTRACTS / "addons" / "automation" / "ext.schema.json"
    schema = json.loads(contract.read_text(encoding="utf-8"))
    tid = new_ticket()

    def write(schema=schema, by="agent:automation", **data):
        t = tickets.ext_set(proj, tid, "automation", json.dumps(data), by, schema=schema)
        return len(t["history"]), t

    first, _ = write(recurring=True, cron="*/5 * * * *", next_run="2026-11-20T00:00:00Z")
    for n in range(50):
        lines, t = write(last_run=f"2026-11-20T01:{n:02d}:00Z", next_run=f"2026-11-20T02:{n:02d}:00Z")
    assert lines == first and t["ext"]["automation"]["last_run"] == "2026-11-20T01:49:00Z"
    assert tickets.load(proj, tid)["revision"] == t["revision"] >= 51  # saved: a newer write is still noticed
    assert write(cron="0 7 * * *", next_run="2026-11-21T07:00:00Z")[0] == first + 1
    assert write(paused=True)[0] == first + 2
    assert write(schema=None, last_run="2026-11-21T07:00:00Z")[0] == first + 3
    assert write(by="human:t", last_run="2026-11-21T08:00:00Z")[0] == first + 4  # only the add-on's own notes
    assert write(by="agent:claude", next_run="2026-11-22T07:00:00Z")[0] == first + 5


def test_closed_ticket_keeps_a_paused_repeat_block_against_an_agent(proj, new_ticket):
    """Removing the whole block of a paused repeat would undo its switch-off: refused for an agent on a
    closed ticket; switching it further off still works, and a person may remove it."""
    tid = new_ticket()
    tickets.ext_set(
        proj, tid, "automation", '{"recurring": true, "paused": true}', "human:t", schema=REPEAT_SCHEMA
    )
    tickets.set_status(proj, tid, "done", "human:t")
    with pytest.raises(Refused, match="This ticket is closed"):
        tickets.ext_unset(proj, tid, "automation", "agent:claude", schema=REPEAT_SCHEMA)
    with pytest.raises(Refused, match="This ticket is closed"):  # removing the mark itself would switch it on
        tickets.ext_unset(proj, tid, "automation.paused", "agent:claude", schema=REPEAT_SCHEMA)
    tickets.ext_set(proj, tid, "automation", '{"recurring": false}', "agent:claude", schema=REPEAT_SCHEMA)
    tickets.ext_unset(proj, tid, "automation", "human:t", schema=REPEAT_SCHEMA)


def test_closed_ticket_repeat_off_needs_the_addon_to_declare_a_repeat(proj, new_ticket):
    """Stored data with a recurring field is not enough (an agent could have written it while the ticket was
    open): without the active add-on's schema declaring the repeat, a closed ticket refuses the agent."""
    tid = new_ticket()
    tickets.ext_set(proj, tid, "notes", '{"recurring": true, "text": "x"}', "agent:claude")
    tickets.set_status(proj, tid, "done", "human:t")
    for write in (
        lambda: tickets.ext_unset(proj, tid, "notes", "agent:claude"),
        lambda: tickets.ext_set(proj, tid, "notes", '{"recurring": false}', "agent:claude"),
        lambda: tickets.ext_unset(proj, tid, "notes", "agent:claude", schema={"properties": {}}),
        lambda: tickets.ext_set(  # declared fields without the switch-off mark are not enough
            proj,
            tid,
            "notes",
            '{"recurring": false}',
            "agent:claude",
            schema={"properties": {"recurring": {"type": "boolean"}}},
        ),
    ):
        with pytest.raises(Refused, match="This ticket is closed"):
            write()


def test_repeat_off_only():
    cur = {"recurring": True, "paused": False, "cron": "0 * * * *"}
    assert tickets.repeat_off_only(cur, {**cur, "recurring": False}, OFF)
    assert tickets.repeat_off_only(cur, {**cur, "paused": True, "recurring": False}, OFF)
    assert tickets.repeat_off_only(cur, dict(cur), OFF)
    assert not tickets.repeat_off_only(cur, {**cur, "recurring": False, "cron": "*/5 * * * *"}, OFF)
    assert not tickets.repeat_off_only({**cur, "recurring": False}, {**cur, "recurring": True}, OFF)
    assert not tickets.repeat_off_only(cur, {**cur, "paused": 1}, OFF)


def test_agent_ext_attach_and_attach_file_work_on_an_open_ticket(proj, new_ticket):
    tid = new_ticket()
    (proj / "proof.txt").write_text("proof\n")
    tickets.ext_set(proj, tid, "demo", '{"a": 1, "b": 2}', "agent:claude")
    tickets.ext_unset(proj, tid, "demo.a", "agent:claude")
    assert tickets.attach(proj, tid, "note.md", b"hello", "agent:claude")["name"] == "note.md"
    assert tickets.attach_file(proj, tid, str(proj / "proof.txt"), None, None, by="agent:claude")


def test_no_agent_callable_op_writes_as_system():
    """An op with a `by` parameter writes as that actor: none of its apply_op calls passes SYSTEM, so an
    agent op can never be disguised as a system write (which the guard does not look at)."""
    import ast

    # the only ops with a `by` that may write as SYSTEM: run bookkeeping of the automation host, and the
    # person-only ask_for_changes (refuses any non-person `by` before it writes)
    bookkeeping = {
        "mark_working",
        "agent_stopped",
        "wait_for_start",
        "wait_for_signin",  # an answer while the helper is signed out: orch's run code only (ORCH-3774)
        "resume_after_start_wait",
        "ask_for_changes",
        "set_prepare",  # where a prepare run stands: written by orch's run code only (ORCH-738), no CLI
    }
    here = Path(tickets.__file__)  # with the files its topics moved to (ORCH-4927)
    trees = [ast.parse(p.read_text(encoding="utf-8")) for p in [here, *here.parent.glob("tickets_*.py")]]
    bad = []
    for fn in (n for tree in trees for n in ast.walk(tree)):
        if not isinstance(fn, ast.FunctionDef) or fn.name in bookkeeping:
            continue
        if "by" not in {a.arg for a in fn.args.args + fn.args.kwonlyargs}:
            continue
        for n in ast.walk(fn):
            if isinstance(n, ast.Call) and ast.unparse(n.func) in ("apply_op", "tickets.apply_op"):
                for k in n.keywords:
                    if k.arg == "by" and ast.unparse(k.value) in ("SYSTEM", "tickets.SYSTEM"):
                        bad.append(f"{fn.name}:{n.lineno}")
    assert not bad, f"ops with a `by` that write as SYSTEM: {bad}"


def test_every_apply_op_call_names_its_actor():
    """apply_op takes `by` (a required keyword): the actor of an agent op, or tickets.SYSTEM. A call
    in the sources that leaves it out would skip the closed-ticket guard, so a new op cannot do that."""
    import ast
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    files = [*(repo / "workspace" / "src").rglob("*.py"), *repo.glob("workspace-addons/*/src/**/*.py")]
    assert files
    missing = []
    for f in files:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            if name == "apply_op" and not any(k.arg == "by" for k in n.keywords):
                missing.append(f"{f.relative_to(repo)}:{n.lineno}")
    assert not missing, f"apply_op without by=: {missing}"


def test_proof_state_reworded_done_when_matches_task_text_loosely():
    done_when = "With 20 queued tickets and no limit set, helpers start in steps. Usage belongs elsewhere."
    c = _c("c1")
    c["text"] = "Add a test: 20 queued tickets, no limit set, helpers start in steps"
    ps = tickets.proof_state(_t([c], done_when=done_when))
    assert ps["uncovered"] == ["Usage belongs elsewhere."]


def test_orch185_note_edit_history_carries_old_and_new_text(proj, new_ticket):
    """ORCH-185: Activity can show the old and new note; the label still says "Changed the note"."""
    tid = new_ticket("Edit me")
    tickets.edit(proj, tid, None, "human:t", {"note": "first words"})
    tickets.edit(proj, tid, None, "human:t", {"note": "second words " * 30})
    lines = [h["text"] for h in read(proj, tid)["history"] if h["text"].startswith("Edited note")]
    assert lines[0] == "Edited note (was: (empty) | now: first words)"
    assert lines[1].startswith("Edited note (was: first words | now: second words")
    assert lines[1].endswith("…)") and len(lines[1]) < 500
    assert tickets.history_line(lines[0]) == "Changed the note"
    assert tickets.history_line("Edited note") == "Changed the note"


def test_history_line_never_shows_a_task_id():
    """ORCH-240: Reopened / Renamed / Linked / Removed lines name the task, never 'c1'."""
    checks = [{"id": "c1", "text": "Write the test"}]
    for stored in (
        "Reopened c1",
        "Reopened c1 (old evidence: note)",
        "Renamed c1 (was: a | now: b)",
        "Linked c1 to Done when",
        "Removed step c2 'Old one' (was done; evidence: note)",
    ):
        shown = tickets.history_line(stored, checks)
        assert not re.search(r"\bc\d+\b", shown), shown
    assert tickets.history_line("Removed step c2 'Old one' (was open)", checks).endswith("Old one")
    assert tickets.history_line("Title changed (was: a | now: b)") == "Changed the title"


def test_rename_title_owner_and_task_keep_old_and_new_text(proj, run, new_ticket):
    """ORCH-240: the Activity can show what changed (was / now)."""
    tid = new_ticket()
    run("ticket", "edit", tid, "--owner", "Anna")
    assert read(proj, tid)["history"][-1]["text"] == "Edited owner (was: (empty) | now: Anna)"
    run("check", "add", tid, "Write the test")
    run("check", "edit", tid, "c1", "Write two tests")
    assert read(proj, tid)["history"][-1]["text"] == "Renamed c1 (was: Write the test | now: Write two tests)"


def test_a_wait_until_a_date_keeps_what_it_waits_for(proj, new_ticket, validate):
    """ORCH-235: Waiting has a date and, when a person gave one, a reason; a blank reason is left out."""
    tid = new_ticket()
    rev = read(proj, tid).get("revision", 0)
    wait = {"kind": "time", "until": "2030-01-01T08:00:00Z", "ref": " The price list "}
    data = {"status": "waiting", "waiting_on": wait}
    tickets.patch(proj, tid, rev, json.dumps(data), "human:t")
    t = read(proj, tid)
    validate(t)
    assert t["waiting_on"] == {"kind": "time", "until": "2030-01-01T08:00:00Z", "ref": "The price list"}
    blank = tickets.waiting_value("time", "  ", "2030-01-01T08:00:00Z")
    assert blank == {"kind": "time", "until": "2030-01-01T08:00:00Z"}
    with pytest.raises(Refused):
        tickets.waiting_value("time", "x" * 201, "2030-01-01T08:00:00Z")


@pytest.mark.parametrize("actor,env_agent", [("agent:codex", None), ("human:me", "codex")])
def test_agent_cannot_wait_on_nothing(proj, new_ticket, monkeypatch, actor, env_agent):
    """ORCH-602: a helper blocked by its sandbox set Waiting with only a summary: no card, no reason shown."""
    monkeypatch.setattr(tickets, "agent_tool", lambda: env_agent)
    tid = new_ticket()
    with pytest.raises(tickets.Refused, match="orch ask"):
        tickets.set_status(proj, tid, "waiting", actor)
    assert tickets.load(proj, tid)["status"] != "waiting"


def test_agent_may_wait_on_a_question_and_a_person_on_nothing(proj, new_ticket, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    tid = new_ticket()
    tickets.set_status(proj, tid, "waiting", "human:me")  # a person keeps it waiting by hand
    assert tickets.load(proj, tid)["status"] == "waiting"
    other = new_ticket()
    tickets.ask(proj, other, "Which folder?", ["A", "B"], "A", "agent:codex")
    tickets.set_status(proj, other, "waiting", "agent:codex")
    assert tickets.load(proj, other)["status"] == "waiting"


@pytest.mark.skipif(
    sys.platform == "win32", reason="time.tzset exists only on Unix; the zone cannot be set here"
)
def test_a_wait_time_without_a_zone_is_this_computers_local_time(monkeypatch):
    import time

    from orch import tickets

    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        assert tickets.parse_time("2026-11-20 08:00") == "2026-11-20T07:00:00Z"
        assert tickets.parse_time("2026-11-20T08:00:00") == "2026-11-20T07:00:00Z"
        assert tickets.parse_time("2026-11-20T08:00:00Z") == "2026-11-20T08:00:00Z"
        assert tickets.parse_time("2026-11-20T08:00:00+02:00") == "2026-11-20T06:00:00Z"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_evidence_at_and_by_are_set_by_the_core(proj, run, new_ticket):
    tid = new_ticket()
    run("check", "add", tid, "Implement")
    ev = '{"type":"note","ref":"x","at":"2099-01-01T00:00:00Z","by":"human:owner"}'
    code, _, _ = run("check", "done", tid, "c1", "--evidence", ev)
    got = read(proj, tid)["checklist"][0]["evidence"][0]
    assert code == 0 and got["at"] < "2099" and got["by"] != "human:owner"


def test_the_unattributed_run_ticket_id_cannot_be_created(proj):
    with pytest.raises(Refused):
        tickets.create(proj, "Sneaky", "agent:test", tid="t_outside")


def test_proof_state_guard_part_needs_no_task():
    # ORCH-3271: "nothing changed on the server" says what must not happen; no task can cover it
    c = _c("c1", covers="the proxy name and the facts")
    ps = tickets.proof_state(
        _t([c], done_when="The proxy name and the facts; nothing changed on the server.")
    )
    assert ps["uncovered"] == []


def test_an_empty_summary_never_replaces_the_handover(proj, run, new_ticket):
    tid = new_ticket()
    assert run("ticket", "summary", tid, "Important handover")[0] == 0
    for empty in ("", "  \n "):
        code, _, err = run("ticket", "summary", tid, empty)
        assert code == 2 and "stays" in err and "orch ticket summary" in err
    assert read(proj, tid)["summary"] == "Important handover"


@pytest.mark.parametrize("options", [("", " "), ("Yes", ""), ("Yes", "Yes"), ("Yes", " yes ")])
def test_answer_buttons_are_never_blank_or_twins(proj, run, new_ticket, options):
    tid = new_ticket()
    code, _, err = run("ask", tid, "Pick", "--option", options[0], "--option", options[1])
    assert code == 2 and "--option" in err
    assert not json.loads(run("ticket", "show", tid, "--json")[1])["questions"]


def test_a_wait_in_the_past_is_refused_and_another_year_is_named(proj, run, new_ticket):
    tid = new_ticket()
    code, _, err = run("wait", tid, "--until", "2020-01-01T09:00")
    assert code == 2 and "in the past" in err and "2020" in err
    assert not read(proj, tid).get("waiting_on")
    code, out, _ = run("wait", tid, "--until", "2999-12-23T09:00")
    assert code == 0 and "2999" in out


def test_finishing_with_an_empty_summary_keeps_the_old_one(proj, run, new_ticket):
    tid = new_ticket()
    assert run("ticket", "summary", tid, "Where it stands")[0] == 0
    code, _, err = run("ticket", "status", tid, "done", "--summary", "")
    assert code == 0, err
    assert read(proj, tid)["summary"] == "Where it stands"


def test_done_when_is_not_split_at_an_abbreviation():
    """ORCH-5160: 'no. 4711' became two parts and one of them showed as having no task."""
    assert tickets.done_when_parts(
        "Order no. 4711 is sent. The list, e.g. Inter, is short; Dr. Meier agrees"
    ) == [
        "Order no. 4711 is sent.",
        "The list, e.g. Inter, is short",
        "Dr. Meier agrees",
    ]
    assert tickets.done_when_parts("Say no. Then stop.") == ["Say no.", "Then stop."]  # a real sentence end
    ps = tickets.proof_state(
        _t([_c("c1", covers="Order no. 4711 is sent")], done_when="Order no. 4711 is sent")
    )
    assert ps["uncovered"] == []


def test_done_when_list_numbers_are_no_parts():
    """Issue 7402: "1." became a part of its own, which no task can cover, so Review was refused twice."""
    dw = "1. A helper changes no other ticket. 2. The docs say so.\n3. A test is green; 4. No file is lost"
    assert tickets.done_when_parts(dw) == [
        "A helper changes no other ticket.",
        "The docs say so.",
        "A test is green",
        "No file is lost",  # still first word "No": a guard, never asked for
    ]
    proven = ["A helper changes no other ticket", "The docs say so", "A test is green"]
    ps = tickets.proof_state(_t([_c("c1", proves=proven)], done_when=dw))
    assert ps["uncovered"] == []
    assert tickets.done_when_parts("The port is 8780. Then stop.") == ["The port is 8780.", "Then stop."]
