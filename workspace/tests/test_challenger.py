"""ORCH-4329 stage 2: the evidence challenger in watch mode (artifacts first, claims marked, seen / not
seen / contradicted with quotes, the big model for visual work, never a silent pass). The call is a stand-in
script."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_pictures import _art, menu

from orch import brake, challenger, runs, tickets

AGENT = "agent:claude"
PR = "https://github.com/acme/app/pull/4474"
DIFF = "diff --git a/menu.js b/menu.js\n+++ b/menu.js\n+  hint.textContent = 'More below';\n"


def _ticket(
    proj, run, new_ticket, title="Left menu: hint when More is cut off", done_when="The menu shows a hint"
):
    tid = new_ticket(title)
    assert run("ticket", "tidy", tid, title, "--description", "d", "--done-when", done_when,
               "--by", "human:tester")[0] == 0  # fmt: skip
    assert run("check", "add", tid, "Show the hint", "--covers", done_when, "--by", "human:tester")[0] == 0
    tickets.set_summary(proj, tid, "The hint shows.", "human:tester")
    return tid


def _stand_in(tmp_path, answer: str, code: int = 0) -> list[list[str]]:
    """A call that writes its argv to a file and prints the answer."""
    script = tmp_path / "call.py"
    seen = tmp_path / "argv.json"
    script.write_text(
        "import json, sys\n"
        f"open({str(seen)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"print({answer!r})\n"
        f"sys.exit({code})\n"
    )
    return [[sys.executable, str(script), "--model", "{model}", "--prompt", "{prompt}", "{pictures}"]]


def _answer(*parts) -> str:
    return "Looked at it.\n" + json.dumps({"parts": [dict(part=p, verdict=v, quote=q) for p, v, q in parts],
                                          "line": "ok"})  # fmt: skip


def test_the_bundle_puts_artifacts_first_and_marks_the_builders_claims(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    after = _art(proj, tid, "menu-after-1280x600.png", menu(300, 600, hint=True))
    run("check", "done", tid, "c1", "--file", after, "--title", "After: hint", "--pr", PR,
        "--command", "node --test menu.test.js", "--note", "I added the hint and it works everywhere",
        "--by", "human:tester")  # fmt: skip
    b = challenger.bundle(proj, tickets.load(proj, tid), diff_of=lambda url: DIFF, head_of=lambda url: "aaa")
    text = b["text"].split("=====TICKET-DATA-")[2]  # the data part (the brief names the marker once)
    assert text.index("ARTIFACTS") < text.index("hint.textContent") < text.index("BUILDER'S CLAIMS")
    assert text.index("BUILDER'S CLAIMS") < text.index("I added the hint and it works everywhere")
    assert "picture 1: menu-after-1280x600.png" in text and len(b["pictures"]) == 1
    assert "ran: node --test menu.test.js" in text
    assert b["parts"] == ["The menu shows a hint"]
    assert b["model"] == challenger.BIG  # visual work: the big model, never skipped


def test_a_cut_diff_says_so_and_code_work_gets_the_small_model(proj, run, new_ticket, monkeypatch):
    monkeypatch.setattr(challenger, "DIFF_MAX", 40)
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    run("check", "done", tid, "c1", "--pr", PR, "--command", "pytest", "--by", "human:tester")
    b = challenger.bundle(
        proj, tickets.load(proj, tid), diff_of=lambda url: DIFF * 5, head_of=lambda url: "aaa"
    )
    assert (
        b["cut"]
        and "[CUT: the rest of" in b["text"]
        and "parts that depend on the rest are not seen" in b["text"]
    )
    assert b["model"] == challenger.SMALL


def test_watch_mode_writes_the_points_and_sends_nothing_back(proj, run, new_ticket, tmp_path, monkeypatch):
    monkeypatch.setattr(challenger, "_gh_diff", lambda url: DIFF)
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts; it resets at midnight")
    run("check", "done", tid, "c1", "--pr", PR, "--command", "pytest", "--by", "human:tester")
    assert (
        run(
            "check",
            "add",
            tid,
            "Reset at midnight",
            "--covers",
            "it resets at midnight",
            "--by",
            "human:tester",
        )[0]
        == 0
    )
    run("check", "done", tid, "c2", "--note", "resets", "--by", "human:tester")
    tickets.set_status(proj, tid, "done", AGENT)
    cmds = _stand_in(tmp_path, _answer(("The counter counts", "seen", "+ count += 1"),
                                       ("it resets at midnight", "not seen", "")))  # fmt: skip
    res = challenger.challenge(
        proj, tickets.load(proj, tid), cmds, diff_of=lambda url: DIFF, head_of=lambda url: "aaa"
    )
    assert res["state"] == "checked"
    assert [p["verdict"] for p in res["parts"]] == ["seen", "not seen"]
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert argv[:2] == ["--model", challenger.SMALL] and argv[3].endswith("prompt.md")
    t = challenger.record(proj, tid, res)
    assert t["status"] == "review"  # watch mode: never sent back
    assert t["challenge"]["state"] == "checked"
    assert t["history"][-1]["text"].startswith(
        "Evidence challenger (watch mode, nothing sent back): 1 of 2 parts of Done when seen. "
        "not seen: “it resets at midnight”"
    )


def test_a_failed_call_is_never_a_silent_pass(proj, run, new_ticket, tmp_path):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    run("check", "done", tid, "c1", "--note", "done", "--by", "human:tester")
    t = tickets.load(proj, tid)
    res = challenger.challenge(proj, t, _stand_in(tmp_path, "credit balance is too low", code=1))
    assert res["state"] == "not checked" and "exit 1" in res["why"]
    assert res["line"].startswith("Not checked by the evidence challenger: ")
    res = challenger.challenge(proj, t, [])
    assert res["state"] == "not checked" and "no call is set up" in res["why"]
    res = challenger.challenge(proj, t, _stand_in(tmp_path, "I think it is fine."))
    assert res["state"] == "not checked" and "no answer line" in res["why"]


def test_a_part_the_answer_leaves_out_is_not_seen():
    v = challenger.parse(_answer(("first part", "seen", "x")), ["first part", "second part"])
    assert [p["verdict"] for p in v["parts"]] == ["seen", "not seen"]
    assert challenger.parse('{"parts": [{"part": "a", "verdict": "maybe"}]}', ["a"]) is None


def test_a_left_out_part_never_gets_its_neighbours_verdict():
    parts = ["A works", "B works", "C works"]
    v = challenger.parse(_answer(("B works", "seen", "b"), ("C works", "seen", "c")), parts)
    assert [p["verdict"] for p in v["parts"]] == ["not seen", "seen", "seen"]
    # as many answers as parts, one in other words: still read by its place
    v = challenger.parse(_answer(("the A thing", "seen", "a"), ("B works", "contradicted", "b"),
                                 ("C works", "seen", "c")), parts)  # fmt: skip
    assert [p["verdict"] for p in v["parts"]] == ["seen", "contradicted", "seen"]
    # a part answered twice and one left out: the one left out is not seen
    v = challenger.parse(
        _answer(("B works", "seen", "b"), ("B works", "seen", "b"), ("C works", "seen", "c")), parts
    )
    assert v["parts"][0]["verdict"] == "not seen"


def test_watch_mode_is_off_by_default_and_only_a_person_turns_it_on(proj, run):
    assert challenger.mode(proj) == "off"
    code, _out, err = run("config", "set", "workflow.evidence_challenger", "watch", "--by", "agent:claude")
    assert code == 2 and "Only a person" in (err + _out)
    assert run("config", "set", "workflow.evidence_challenger", "watch", "--by", "human:tester")[0] == 0
    assert challenger.mode(proj) == "watch"


def test_the_move_to_review_starts_the_challenger_only_in_watch_mode(proj, run, new_ticket, monkeypatch):
    started = []
    monkeypatch.setattr(challenger, "start", lambda root, tid: started.append(tid) or True)
    tid = _ticket(proj, run, new_ticket, "Water the plants", "The plants are watered")
    run("check", "done", tid, "c1", "--note", "watered", "--by", "human:tester")
    tickets.set_status(proj, tid, "done", AGENT)
    assert started == [tid]  # start() itself returns at once while the mode is off
    tid2 = _ticket(proj, run, new_ticket, "Water the roses", "The roses are watered")
    run("check", "done", tid2, "c1", "--note", "watered", "--by", "human:tester")
    tickets.set_status(proj, tid2, "review", "human:tester")
    assert started == [tid]  # a person's move: no challenge


def test_helpers_cannot_run_the_challenger_or_set_its_call(proj, run, new_ticket, monkeypatch):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out, err = run("review", "challenge", tid, "--dry-run")
    assert code != 0 and "Only a person" in (out + err)
    monkeypatch.delenv("CLAUDECODE")
    code, out, err = run("config", "set", "workflow.evidence_challenger_call", "relative/call.py {prompt}",
                         "--by", "human:tester")  # fmt: skip
    assert code == 2 and "full path" in (out + err)


def test_a_line_that_looks_like_a_secret_is_held_back_not_the_whole_check(proj, run, new_ticket, tmp_path):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    run("check", "done", tid, "c1", "--pr", PR, "--command", "pytest", "--by", "human:tester")
    fake = '+    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig12345"\n'
    cmds = _stand_in(tmp_path, _answer(("The counter counts", "seen", "+ count += 1")))
    res = challenger.challenge(
        proj, tickets.load(proj, tid), cmds, diff_of=lambda url: DIFF + fake, head_of=lambda url: "aaa"
    )
    assert res["state"] == "checked" and res["held_back"] == 1
    sent = json.loads((tmp_path / "argv.json").read_text())[3]
    assert (
        sent
    )  # the prompt file was given; its text is gone with the temp folder, the count says what was held


def test_a_private_key_in_the_work_sends_nothing():
    pem = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\nabcdefghijklmnop\n"
    pem += "-----END PRIVATE KEY-----"
    b = {"text": "Done when: x\n+" + pem + "\n"}
    assert challenger.hold_back(b, None) == -1


def test_the_bundle_says_what_orch_knows_of_a_linked_pull_request(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts; merged through the queue")
    tickets.ref_add(proj, tid, PR, "agent:x")
    t = tickets.load(proj, tid)
    t["refs"][0].update(kind="github-pr", status="merged")
    tickets.save(proj, t)
    b = challenger.bundle(proj, tickets.load(proj, tid), diff_of=lambda url: DIFF, head_of=lambda url: "aaa")
    data = b["text"].split("=====TICKET-DATA-")[2]
    assert f"linked, as orch recorded it: {PR} (merged)" in data.split("BUILDER'S CLAIMS")[0]


def test_parse_skips_prose_that_looks_like_the_answer():
    good = _answer(("a", "seen", "x"))
    v = challenger.parse(good + '\n{"parts": I said this before}', ["a"])
    assert v and v["parts"][0]["verdict"] == "seen"


def test_one_paid_call_per_ticket_at_a_time(proj, run, new_ticket, monkeypatch):
    spawned = []
    real = challenger.subprocess.Popen

    def popen(cmd, *a, **k):  # count the challenger's own starts; `ps` for a lock owner runs for real
        if "orch.challenger" not in cmd:
            return real(cmd, *a, **k)
        spawned.append(cmd)

    monkeypatch.setattr(challenger.subprocess, "Popen", popen)
    assert run("config", "set", "workflow.evidence_challenger", "watch", "--by", "human:tester")[0] == 0
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    assert challenger.start(proj, tid) is True
    assert challenger.start(proj, tid) is False  # a loop of moves to Review never spends twice
    assert len(spawned) == 1


def test_a_paused_workspace_pays_for_no_check_and_says_so(proj, run, new_ticket, monkeypatch):
    """`orch pause` stops all automation (R8.6), the paid call too; the ticket says so."""
    spawned, real = [], subprocess.Popen

    def popen(argv, *a, **k):  # only the paid call's process; the ps and git calls around it are real
        return spawned.append(argv) if "orch.challenger" in argv else real(argv, *a, **k)

    monkeypatch.setattr(challenger.subprocess, "Popen", popen)
    assert run("config", "set", "workflow.evidence_challenger", "watch", "--by", "human:tester")[0] == 0
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    run("check", "done", tid, "c1", "--note", "counted", "--by", "human:tester")
    tickets.set_status(proj, tid, "review", "human:tester")
    brake.pause(proj, "human:tester")
    assert challenger.start(proj, tid) is False and spawned == []
    t = tickets.load(proj, tid)
    assert t["challenge"]["state"] == "not checked" and "paused" in t["challenge"]["why"]
    assert "Not checked by the evidence challenger: automation is paused" in t["history"][-1]["text"]
    brake.resume(proj)
    assert challenger.start(proj, tid) is True and len(spawned) == 1  # the pause left no cooldown behind


def test_a_result_is_not_written_once_the_ticket_left_review(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    res = {
        "at": "x",
        "state": "not checked",
        "why": "test",
        "line": "Not checked by the evidence challenger: test",
    }
    with pytest.raises(tickets.Refused):
        challenger.record(proj, tid, res)  # still in progress, never in Review
    assert "challenge" not in tickets.load(proj, tid)


def test_a_picture_that_shows_a_secret_is_held_back(proj, tmp_path):
    pic = tmp_path / "shot.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"ghp_" + b"A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8")
    assert challenger._picture_has_secret(pic, proj) is True
    clean = tmp_path / "clean.png"
    clean.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    assert challenger._picture_has_secret(clean, proj) is False


def _pick_card(proj, tid, answer):
    _art(proj, tid, "draft-a.png", menu(300, 200, hint=False))
    _art(proj, tid, "draft-b.png", menu(300, 200, hint=True))
    t = tickets.load(proj, tid)
    opts = [
        {
            "id": k,
            "title": f"Draft {k}",
            "preview": {"type": "img", "src": f"artifacts/draft-{k.lower()}.png"},
        }
        for k in ("A", "B")
    ]
    card = {"kind": "choice", "preview": {"type": "options", "options": opts}}
    t.setdefault("questions", []).append({"id": "q1", "text": "Which?", "card": card, "answer": answer})
    tickets.save(proj, t)


def test_the_picked_draft_is_shown_as_the_look_to_match_not_the_result(proj, run, new_ticket):
    parent = _ticket(proj, run, new_ticket, "Pick a menu", "One is picked")
    _pick_card(proj, parent, "Use B with 1 change: bigger hint")
    tid = _ticket(proj, run, new_ticket, "Build the menu", "The menu matches the picked draft")
    t = tickets.load(proj, tid)
    t["parent"] = parent
    tickets.save(proj, t)
    b = challenger.bundle(proj, tickets.load(proj, tid), diff_of=lambda url: DIFF, head_of=lambda url: "aaa")
    assert [Path(p).name for p in b["pictures"]] == ["draft-b.png"]
    assert "the draft the person picked on" in b["text"] and "bigger hint" in b["text"]
    assert "NOT the result" in b["text"]


def test_an_open_pick_shows_no_draft(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Pick a menu", "One is picked")
    _pick_card(proj, tid, None)
    assert challenger.picked_drafts(proj, tickets.load(proj, tid)) == []


def test_by_hand_a_ticket_not_in_review_is_refused_before_the_paid_call(proj, run, new_ticket, monkeypatch):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    paid = []

    def call(root, ticket):
        paid.append(ticket["id"])
        return {"at": "x", "state": "not checked", "why": "test", "line": "Not checked: test"}

    monkeypatch.setattr(challenger, "challenge", call)
    code, out, err = run("review", "challenge", tid)
    assert code == 2 and paid == []
    assert "not in Review" in (out + err) and "--dry-run" in (out + err)
    assert run("review", "challenge", tid, "--dry-run")[0] == 0 and paid == [tid]  # only looks: any status


def test_a_start_removes_old_cooldown_files_and_keeps_the_fresh_ones(proj, run, new_ticket, monkeypatch):
    real = challenger.subprocess.Popen
    monkeypatch.setattr(
        challenger.subprocess,
        "Popen",
        lambda argv, *a, **k: None if "orch.challenger" in argv else real(argv, *a, **k),
    )
    assert run("config", "set", "workflow.evidence_challenger", "watch", "--by", "human:tester")[0] == 0
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    folder = runs.run_dir(proj)
    folder.mkdir(parents=True, exist_ok=True)
    old, fresh, other = (folder / n for n in ("challenger.t_old.lock", "challenger.t_new.lock", "own.lock"))
    for f in (old, fresh, other):
        f.write_text("1")
    past = time.time() - challenger.LOCK_S - 60
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    assert challenger.start(proj, tid) is True
    assert not old.exists() and fresh.exists() and other.exists()
    assert (folder / f"challenger.{tid}.lock").exists()


def test_points_already_paid_for_are_shown_when_the_ticket_left_review_meanwhile(
    proj, run, new_ticket, monkeypatch
):
    tid = _ticket(proj, run, new_ticket, "Fix the counter", "The counter counts")
    run("check", "done", tid, "c1", "--note", "counted", "--by", "human:tester")
    tickets.set_status(proj, tid, "review", "human:tester")
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)

    def call(root, ticket):  # the person moves it on while the call runs
        tickets.set_status(proj, tid, "active", "human:tester")
        return {"at": "x", "state": "checked", "parts": [], "line": "1 of 1 seen"}

    monkeypatch.setattr(challenger, "challenge", call)
    code, out, _err = run("review", "challenge", tid)
    assert code == 0 and "1 of 1 seen" in out and "not written on the ticket" in out
    assert "challenge" not in tickets.load(proj, tid)
