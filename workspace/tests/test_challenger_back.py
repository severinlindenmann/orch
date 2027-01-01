"""ORCH-4329 part 3: the evidence challenger sends work back (workflow.evidence_challenger on)."""

from __future__ import annotations

import sys

import pytest
from test_challenger import AGENT, PR, _ticket

from orch import brake, challenger, lookreview, proofcheck, reviewer, runs, tickets

DW = "The counter counts; it resets at midnight"


@pytest.fixture
def on(proj, run, monkeypatch):
    assert run("config", "set", "workflow.evidence_challenger", "on", "--by", "human:tester")[0] == 0
    monkeypatch.setattr(challenger, "start", lambda root, tid: True)  # no process of its own here
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, *a, **k: started.append(tid))
    times = iter(f"2027-01-01T10:{m:02d}:00Z" for m in range(60))  # each move to Review at its own time
    real = proofcheck.record
    monkeypatch.setattr(proofcheck, "record", lambda t, res, at, n: real(t, res, next(times), n))
    return started


def _review(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", DW)
    assert (
        run("check", "add", tid, "Midnight", "--covers", "it resets at midnight", "--by", "human:tester")[0]
        == 0
    )
    run("check", "done", tid, "c1", "--pr", PR, "--command", "pytest", "--by", "human:tester")
    run("check", "done", tid, "c2", "--note", "resets", "--by", "human:tester")
    return tickets.set_status(proj, tid, "done", AGENT)


def _say(proj, tid, first, second):
    """What main() does with an answer."""
    t = tickets.load(proj, tid)
    parts = [
        {"part": p, "verdict": v, "quote": "q"}
        for p, v in zip(challenger.parts_of(t), (first, second), strict=True)
    ]
    res = {"at": tickets.now(), "state": "checked", "model": challenger.SMALL, "parts": parts, "cut": False,
           "missing": [], "mode": challenger.mode(proj), "move": challenger._move(t),
           "judged": challenger.fingerprint(t)}  # fmt: skip
    res["line"] = challenger.line(res)
    challenger.record(proj, tid, res)
    return challenger.send_back(proj, tid, res["move"])


def _again(proj, run, tid):
    t = tickets.load(proj, tid)
    for c in t["checklist"]:
        if not c["done"]:
            run("check", "done", tid, c["id"], "--note", "shown now", "--by", "human:tester")
    return tickets.set_status(proj, tid, "done", AGENT)


def test_a_part_not_seen_goes_back_once_with_what_to_do(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    assert _say(proj, tid, "seen", "not seen") is True
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and on == [tid] and reviewer.rounds(proj, tid) == 1
    note = t["checklist"][-1]["text"]
    assert "it resets at midnight" in note and "The counter counts" not in note and "check record" in note
    assert any(h["text"].startswith("Evidence challenger: 1 of 2") for h in t["history"])


def test_everything_seen_sends_nothing_back(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    assert _say(proj, tid, "seen", "seen") is False
    assert tickets.load(proj, tid)["status"] == "review" and reviewer.rounds(proj, tid) == 0


def test_round_two_checks_only_what_round_one_asked(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    assert _say(proj, tid, "seen", "not seen") is True
    _again(proj, run, tid)
    assert _say(proj, tid, "not seen", "seen") is False  # a new doubt: the person's, not another round
    assert tickets.load(proj, tid)["status"] == "review" and reviewer.rounds(proj, tid) == 1


def test_two_rounds_in_all_then_it_is_the_persons(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    for _ in range(2):
        assert _say(proj, tid, "seen", "contradicted") is True
        _again(proj, run, tid)
    assert _say(proj, tid, "seen", "contradicted") is False
    t = tickets.load(proj, tid)
    assert t["status"] == "review" and reviewer.rounds(proj, tid) == 2
    assert "Sent back twice already" in t["history"][-1]["text"]


def test_a_long_list_still_fits_the_note(proj, run, new_ticket, on, monkeypatch):
    tid = _review(proj, run, new_ticket)["id"]
    move = challenger._move(tickets.load(proj, tid))
    parts = [{"part": f"{i} " + "x" * 298, "verdict": "not seen", "quote": "y" * 200} for i in range(12)]
    res = {"at": "x", "state": "checked", "parts": parts, "mode": "on", "move": move, "line": "l"}
    challenger.record(proj, tid, res)
    assert challenger.send_back(proj, tid, move) is True
    assert "and 7 more on the ticket" in tickets.load(proj, tid)["checklist"][-1]["text"]


def test_what_is_the_persons_is_never_sent_back(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    assert run("ask", tid, "Blue or green?", "--option", "Blue", "--option", "Green", "--by", AGENT)[0] == 0
    tickets.apply_op(proj, tid, lambda t: t.update(status="review"), by="human:tester")
    assert _say(proj, tid, "seen", "not seen") is False  # a question waits for the person
    other = _review(proj, run, new_ticket)["id"]
    brake.pause(proj, "human:tester")
    assert _say(proj, other, "seen", "not seen") is False
    brake.resume(proj)
    assert challenger.send_back(proj, other, "an older move") is False
    assert run("config", "set", "workflow.evidence_challenger", "watch", "--by", "human:tester")[0] == 0
    assert _say(proj, other, "seen", "not seen") is False
    assert tickets.load(proj, other)["status"] == "review" and reviewer.rounds(proj, other) == 0


def test_only_a_send_back_skips_the_cooldown_and_only_once(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    first = tickets.load(proj, tid)
    lock = proj / "lock"
    lock.write_text(challenger._move(first))
    assert challenger._fixed(first, lock) is False
    _say(proj, tid, "seen", "not seen")
    again = _again(proj, run, tid)
    assert challenger._fixed(again, lock) is True
    lock.write_text(challenger._move(again))  # the new check started; its answer never came
    tickets.set_status(proj, tid, "active", AGENT)
    assert challenger._fixed(_again(proj, run, tid), lock) is False


def test_an_answer_about_an_older_move_is_not_written(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    res = {"at": "x", "state": "checked", "parts": [], "line": "l", "move": "older"}
    with pytest.raises(tickets.Refused, match="Review again meanwhile"):
        challenger.record(proj, tid, res)


def test_the_reviewer_waits_while_the_evidence_is_checked(proj, run, new_ticket, on):
    t = _review(proj, run, new_ticket)
    assert challenger.pending(proj, t) is False  # nothing started
    just_now = {**t, "proof_check": {"at": tickets.now()}}
    assert challenger.pending(proj, just_now) is True  # the check's process is on its way
    lock = runs.run_dir(proj) / f"challenger.{t['id']}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(challenger._move(t))
    assert challenger.pending(proj, t) is True
    assert run("config", "set", "workflow.reviewer", "on", "--by", "human:tester")[0] == 0
    res = reviewer.run(proj, facts_of=lambda u: None)
    assert [a for a in res["actions"] if a["ticket"] == t["id"]] == []
    _say(proj, t["id"], "seen", "seen")
    assert challenger.pending(proj, tickets.load(proj, t["id"])) is False


def test_the_points_decide_instead_of_a_second_look(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    t = tickets.load(proj, tid)
    big = "too big for a small fix (12 files, 900 lines)."
    assert lookreview.by_points(t, {"code"}, big) is None  # not checked
    _say(proj, tid, "seen", "seen")
    t = tickets.load(proj, tid)
    assert lookreview.by_points(t, {"code", "test"}, big)["verdict"] == "accept"
    assert lookreview.by_points(t, {"code", "look"}, big) is None
    assert lookreview.by_points(t, {"code"}, "adds a command or a setting (1 file).") is None
    t["challenge"]["cut"] = True
    assert lookreview.by_points(t, {"code"}, big) is None
    t["challenge"]["cut"] = False
    assert lookreview.by_points({**t, "done_when": DW + "; a third part"}, {"code"}, big) is None
    for word in ("not seen", "contradicted"):
        doubt = [t["challenge"]["parts"][0], {**t["challenge"]["parts"][1], "verdict": word}]
        unsure = {**t, "challenge": {**t["challenge"], "parts": doubt}}
        assert lookreview.by_points(unsure, {"code"}, big) is None
    more = {**t, "checklist": [{**t["checklist"][0], "evidence": []}, *t["checklist"][1:]]}
    assert lookreview.by_points(more, {"code"}, big) is None  # the evidence changed since
    edited = {**t, "done_when": DW.replace("midnight", "noon")}
    assert lookreview.by_points(edited, {"code"}, big) is None  # as many parts, other words
    t["challenge"]["move"] = "older"
    assert lookreview.by_points(t, {"code"}, big) is None


def test_an_accept_needs_the_commit_and_the_files_it_read(proj, run, new_ticket, on, tmp_path):
    """New commits, or a file written over, after the check read them: the person's."""
    url = "https://github.com/acme/shop/pull/7"
    tid = _review(proj, run, new_ticket)["id"]
    human = "human:tester"
    note = proj / ".orch/tickets" / tid / "artifacts/export.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("The export runs every night.")
    tickets.apply_op(proj, tid, lambda t: t["checklist"][0]["evidence"].extend(
        [{"type": "file", "ref": "artifacts/export.md"}, {"type": "pr", "ref": url}]), by=human)  # fmt: skip
    t = tickets.load(proj, tid)
    b = challenger.bundle(proj, t, diff_of=lambda u: "+ code", head_of=lambda u: "aaa")
    assert b["heads"][url] == "aaa" and list(b["files"]) == [note.relative_to(proj).as_posix()]
    t["challenge"] = {"heads": b["heads"], "files": b["files"]}
    fact = {"url": url, "head": "aaa"}
    assert challenger.same_work(proj, t, [fact]) is True
    assert challenger.same_work(proj, t, [{**fact, "head": "bbb"}]) is False
    assert challenger.same_work(proj, t, [{**fact, "head": None}]) is False
    assert challenger.same_work(proj, t, [fact, {"url": url + "8", "head": "ccc"}]) is False  # never read
    note.write_text("Something else.")
    assert challenger.same_work(proj, t, [fact]) is False
    assert challenger.same_work(proj, {**t, "challenge": {}}, [fact]) is False
    moving = iter("abcd")  # a commit came in while the diff was read
    assert challenger.bundle(proj, t, lambda u: "+ code", lambda u: next(moving))["heads"] == {}


def test_the_call_gets_a_copy_of_the_picture_that_was_scanned(tmp_path):
    shot = tmp_path / "shot.PNG"
    shot.write_bytes(b"scanned")
    code = "import json,sys; d=open(sys.argv[1],'rb').read().decode(); print(json.dumps({'parts': "
    code += "[{'part': 'a', 'verdict': 'seen', 'quote': d + sys.argv[1]}], 'line': ''}))"
    cmds = [[sys.executable, "-c", code, "{pictures}"]]
    b = {"text": "t", "model": "m", "parts": ["a"], "pictures": [str(shot)],
         "picture_hashes": [challenger._file_hash(shot)]}  # fmt: skip
    _name, v, failed = challenger.run_commands(cmds, b)
    assert failed == [] and v["parts"][0]["quote"].startswith("scanned")
    assert str(shot) not in v["parts"][0]["quote"]
    shot.write_bytes(b"swapped")
    assert challenger.run_commands(cmds, b) == ("", None, ["picture 1 changed while it was read"])


def test_triage_with_points_leaves_changed_work_to_the_person(proj, run, new_ticket, on):
    tid = _review(proj, run, new_ticket)["id"]
    _say(proj, tid, "seen", "seen")
    t = tickets.load(proj, tid)
    url = "https://github.com/acme/shop/pull/7"
    t["challenge"] |= {"heads": {url: "aaa"}, "files": {}}
    fact = {"url": url, "state": "MERGED", "green": True, "merged_at": "2099-01-01T00:00:00+00:00",
            "files": [{"path": "src/export.py"}], "head": "aaa"}  # fmt: skip
    res = {"verdict": "leave", "why": "too big for a small fix (12 files, 900 lines)."}
    assert lookreview.triage(t, [fact], res, 0, proj, True)["verdict"] == "accept"
    assert lookreview.triage(t, [{**fact, "head": "bbb"}], res, 0, proj, True) is None


def test_a_move_that_is_not_checked_again_says_so(proj, run, new_ticket, monkeypatch):
    assert run("config", "set", "workflow.evidence_challenger", "on", "--by", "human:tester")[0] == 0
    spawned, real = [], challenger.subprocess.Popen

    def popen(cmd, *a, **k):  # the paid call's process only; ps and git run for real
        return spawned.append(cmd) if "orch.challenger" in cmd else real(cmd, *a, **k)

    monkeypatch.setattr(challenger.subprocess, "Popen", popen)
    tid = _ticket(proj, run, new_ticket, "Water the plants", "The plants are watered")
    run("check", "done", tid, "c1", "--note", "watered", "--by", "human:tester")
    tickets.set_status(proj, tid, "review", "human:tester")
    tickets.apply_op(proj, tid, lambda t: t.update(proof_check={"at": "now"}), by="human:tester")
    lock = runs.run_dir(proj) / f"challenger.{tid}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("an earlier move")
    assert challenger.start(proj, tid) is False and spawned == []
    t = tickets.load(proj, tid)
    assert t["challenge"]["state"] == "not checked" and "within 15 minutes" in t["history"][-1]["text"]


def test_on_is_a_persons_choice(proj, run):
    code, out, err = run("config", "set", "workflow.evidence_challenger", "on", "--by", "agent:claude")
    assert code == 2 and "Only a person" in out + err
    code, out, _ = run("config", "set", "workflow.evidence_challenger", "on", "--by", "human:tester")
    assert code == 0 and "sends the work back" in out
