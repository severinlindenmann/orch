"""ORCH-3520 (owner pick A, 9 Dec): the Reviewer checks a draft ticket the owner already picked instead of
leaving it as "not sure": the pick is built (pictures after the pick), pull requests merged green, every step
has evidence, a follow-up the helper promised has its ticket and is finished. Never accepted (ORCH-582): sent
back once with what is missing, or left as ready with what was checked; the card says that, not a problem."""

import json
import os
import sys
import time

import pytest

from orch import review, reviewer, runs, stuck, tickets
from orch.errors import Refused

PR = "https://github.com/acme/app/pull/12"
ME = "human:pat"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


@pytest.fixture(autouse=True)
def no_starts(monkeypatch):
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: {"run": "r_x"})
    monkeypatch.delenv("ORCH_TICKET", raising=False)


@pytest.fixture
def facts(monkeypatch):
    f = {
        "url": PR, "number": 12, "state": "MERGED", "green": True, "checks": 17, "failed": 0,
        "merged_at": "2999-01-01T00:00:00Z",
        "files": [{"path": "workspace/src/orch/web/page.css", "additions": 20, "deletions": 4}],
        "added": {},
    }  # fmt: skip
    monkeypatch.setattr(reviewer, "pr_facts", lambda url: f if url == PR else None)
    return f


def _ticket(proj, run, new_ticket):
    """A design ticket: the owner picks B of two pictures, the helper builds it and links the pull request."""
    assert run("config", "set", "workflow.reviewer", "on", "--by", "human:tester")[0] == 0
    tid = new_ticket("Publish page look")
    assert run("ticket", "tidy", tid, "Publish page look", "--description", "d", "--done-when",
               "the page is built", "--by", "human:tester")[0] == 0  # fmt: skip
    (proj / "a.png").write_bytes(PNG)
    (proj / "b.png").write_bytes(PNG)
    args = ["ask", tid, "Which look?", "--choose", "Which look?", "--then", "I build it."]
    args += ["--option", "A=Quiet:a.png", "--option", "B=Pinned:b.png", "--json", "--by", "agent:x"]
    code, out, err = run(*args)
    assert code == 0, out + err
    qid = json.loads(out)["id"]
    review.decide(proj, tid, qid, "ok", "B", by=ME, via="dashboard", person=True)
    assert (
        run("check", "add", tid, "Build the page", "--covers", "the page is built", "--by", "agent:x")[0] == 0
    )
    return tid


def _built(proj, run, tid, summary="Built pick B; pins stay on top."):
    (proj / "after.png").write_bytes(PNG)
    assert run("check", "done", tid, "c1", "--pr", PR, "--file", "after.png", "--by", "agent:x")[0] == 0
    tickets.set_summary(proj, tid, summary, "agent:x")
    tickets.set_status(proj, tid, "review", "human:tester")


def _row(proj, tid):
    (row,) = [a for a in reviewer.run(proj)["actions"] if a["ticket"] == tid]
    return row


def test_a_built_pick_is_ready_for_the_owner_with_what_was_checked(proj, run, new_ticket, facts):
    tid = _ticket(proj, run, new_ticket)
    _built(proj, run, tid)
    row = _row(proj, tid)
    assert row["verdict"] == "leave" and row.get("ready")
    assert row["why"].startswith(reviewer.READY + "you picked B on ")
    assert "1 picture of the built result" in row["why"] and "pull request #12 merged green" in row["why"]
    t = tickets.load(proj, tid)
    assert t["status"] == "review"  # never accepted by the Reviewer: only the owner
    assert t["history"][-1]["text"].startswith(
        "Checked by the Reviewer, ready for you to accept: you picked B"
    )
    with pytest.raises(Refused, match="This ticket carries a draft"):
        tickets.accept_for_owner(proj, tid, "looks fine")
    # the card says what was checked, not "Problem found" / "not sure"; no stuck "not sure" row on Home
    card = review.check_card(t, proj)
    assert card["why"].startswith("The Reviewer checked: You picked B")
    assert card["preview"]["headline"] == review.READY_ASK
    # ORCH-3597: the page names the ticket beside the Reviewer's words; the card says which words they are
    assert card["ask"] == review.READY_ASK and card["title"] == t["title"]
    assert "Problem found" not in json.dumps(card) and "not sure" not in json.dumps(card)
    assert stuck._unsure_rows(proj, [t], 0.0) == []


def test_no_picture_after_the_pick_sends_it_back_once(proj, run, new_ticket, facts):
    tid = _ticket(proj, run, new_ticket)
    assert run("check", "done", tid, "c1", "--pr", PR, "--by", "agent:x")[0] == 0
    tickets.set_status(proj, tid, "review", "human:tester")
    row = _row(proj, tid)
    assert row["verdict"] == "back"
    assert "you picked B on" in row["why"] and "no picture of the built result" in row["why"]
    assert tickets.load(proj, tid)["status"] != "review"


def test_a_promised_follow_up_without_a_ticket_sends_it_back(proj, run, new_ticket, facts):
    tid = _ticket(proj, run, new_ticket)
    _built(proj, run, tid, "Bug fixes merged. The picked look changes come as a follow-up.")
    row = _row(proj, tid)
    assert row["verdict"] == "back" and "there is no follow-up ticket" in row["why"]


def test_a_follow_up_sub_ticket_must_be_finished_before_it_is_ready(proj, run, new_ticket, facts):
    tid = _ticket(proj, run, new_ticket)
    sub = tickets.create(proj, "Publish page: the picked look changes", "agent:x", parent=tid)["id"]
    _built(proj, run, tid, "Bug fixes merged. The picked look changes come as a follow-up.")
    row = _row(proj, tid)
    assert row["verdict"] == "wait" and "is not finished yet" in row["why"]
    tickets.set_status(proj, sub, "review", "human:tester")  # the parent itself does not change
    row = _row(proj, tid)
    assert row.get("ready") and "follow-up" in row["why"] and "finished" in row["why"]


def test_an_unmerged_pull_request_is_missing_work_not_unsure(proj, run, new_ticket, facts):
    facts["state"] = "OPEN"
    tid = _ticket(proj, run, new_ticket)
    _built(proj, run, tid)
    row = _row(proj, tid)
    assert row["verdict"] == "back" and "pull request #12 is not merged yet" in row["why"]


def test_red_checks_of_one_merged_inside_another_never_send_it_back(
    proj, run, new_ticket, facts, monkeypatch
):
    """#6866: a draft's gate is red on purpose; the one it was merged inside counts, when it is linked."""
    big = "https://github.com/acme/app/pull/20"
    facts.update(green=False, inside=[big])
    tid = _ticket(proj, run, new_ticket)
    _built(proj, run, tid)
    row = _row(proj, tid)
    assert row["verdict"] == "leave" and not row.get("ready")
    assert "#12 was merged inside pull request #20, which is not linked here" in row["why"]
    linked = {PR: facts, big: {**facts, "url": big, "number": 20, "green": True, "inside": []}}
    monkeypatch.setattr(reviewer, "pr_facts", linked.get)
    assert run("ref", "add", tid, big, "--by", "human:tester")[0] == 0
    row = _row(proj, tid)
    assert row.get("ready"), row
    linked[big]["release"] = True  # a release excuses nothing: not ready
    tickets.set_status(proj, tid, "active", "human:tester")
    tickets.set_status(proj, tid, "review", "human:tester")
    assert not _row(proj, tid).get("ready")


def test_the_card_then_line_written_before_the_pick_is_no_promise(proj, run, new_ticket, facts):
    tid = _ticket(proj, run, new_ticket)
    _built(proj, run, tid)
    assert reviewer.follow_up_words(tickets.load(proj, tid), 0.0) == []


def test_a_draft_card_of_the_built_result_counts_and_is_no_new_pick():
    """ORCH-3484's shape: pick C on a choice, then 'Approved' on a draft card showing the built result."""
    choice = {
        "id": "q2", "answer": "Use C",
        "asked_at": "2026-12-08T16:38:00Z", "answered_at": "2026-12-08T16:51:00Z",
        "decision": {"picked": "C"},
        "card": {"kind": "choice", "preview": {"type": "options", "options": [
            {"id": "C", "preview": {"type": "img", "src": "c.png"}}]}},
    }  # fmt: skip
    built = {
        "id": "q3", "answer": "Approved",
        "asked_at": "2026-12-08T17:57:00Z", "answered_at": "2026-12-08T17:58:00Z",
        "decision": {"picked": None, "action": "approve"},
        "card": {"kind": "draft", "preview": {"type": "page", "src": "shots.html"}},
    }  # fmt: skip
    t = {"id": "t_x", "questions": [choice, built], "checklist": []}
    pick = reviewer.last_pick(t)
    assert pick["id"] == "q2" and reviewer.pick_words(pick).startswith("you picked C on ")
    since = reviewer._at(pick["answered_at"])
    assert reviewer.pictures_after(t, since) == 1
    assert reviewer.result_approved(t, since).startswith("you answered Approved on the built result")


def test_negated_or_unrelated_words_are_no_promise_and_utf_8_is_no_ticket(proj, run, new_ticket, facts):
    tid = _ticket(proj, run, new_ticket)
    _built(proj, run, tid, "Built pick B. No follow-up ticket is needed. Files are saved as UTF-8 now.")
    assert _row(proj, tid).get("ready")


def test_the_result_card_shows_each_picture_once_and_not_the_options(proj, run, new_ticket, facts):
    """ORCH-3599 (validation r6): the result picture showed twice (its evidence with the title, then the same
    file in artifacts/) and the two option pictures of the pick came along."""
    assert run("config", "set", "workflow.reviewer", "on", "--by", "human:tester")[0] == 0
    tid = new_ticket("Poster")
    art = proj / ".orch" / "tickets" / tid / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (art / "plakat-a.png").write_bytes(PNG)
    (art / "plakat-b.png").write_bytes(PNG + b"b")
    args = ["ask", tid, "Which poster?", "--choose", "Poster", "--then", "I build it."]
    args += ["--option", f"A=Blue:{art / 'plakat-a.png'}", "--option", f"B=Red:{art / 'plakat-b.png'}"]
    code, out, err = run(*args, "--json", "--by", "agent:x")
    assert code == 0, out + err
    review.decide(proj, tid, json.loads(out)["id"], "ok", "A", by=ME, via="dashboard", person=True)
    assert run("check", "add", tid, "Build it", "--by", "agent:x")[0] == 0
    before = review.check_card(tickets.load(proj, tid), proj)["files"]  # no result picture yet: kept
    assert [f["name"] for f in before] == ["plakat-a.png", "plakat-b.png"]
    (art / "plakat-blau-druck.png").write_bytes(PNG + b"druck")
    (art / "notes.png").write_bytes(PNG + b"other")
    code, out, err = run(
        "check", "done", tid, "c1", "--file", str(art / "plakat-blau-druck.png"),
        "--title", "Plakat blau in Druckgrösse", "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err
    files = review.check_card(tickets.load(proj, tid), proj)["files"]
    assert [f["name"] for f in files] == ["Plakat blau in Druckgrösse", "notes.png"]


def test_a_result_saved_again_after_its_evidence_shows_on_the_card(proj, run, new_ticket):
    """ORCH-5461: a helper saves the picture again after ticking its step: the card shows the new version and
    its digest changes (it kept the old copy only). Saving the same bytes again changes nothing."""
    tid = new_ticket("Poster")
    art = proj / ".orch" / "tickets" / tid / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    f = art / "poster.png"
    f.write_bytes(PNG)
    assert run("check", "add", tid, "Build it", "--by", "agent:x")[0] == 0
    code, out, err = run("check", "done", tid, "c1", "--file", str(f), "--title", "Poster", "--by", "agent:x")
    assert code == 0, out + err

    def card():
        t = tickets.load(proj, tid)
        return [x["name"] for x in review.check_card(t, proj)["files"]], review.check_digest(t, proj)

    first = card()
    assert first[0] == ["Poster"]
    later = f.stat().st_mtime + 60
    f.write_bytes(PNG)
    os.utime(f, (later, later))
    assert card() == first  # the same bytes, only saved again
    f.write_bytes(PNG[:-1] + b"~")  # the same size, another picture
    os.utime(f, (later + 60, later + 60))
    second = card()
    assert second[0] == ["Poster", "poster.png"] and second[1] != first[1]
    f.write_bytes(PNG + b"second version")
    assert card()[0] == ["Poster", "poster.png"]
    if sys.platform != "win32":  # there ctime is the creation time
        time.sleep(0.05)  # file times are coarse on Linux
        f.write_bytes(PNG[:-1] + b"!")  # an earlier render moved back: same size, an older time (cp -p, mv)
        os.utime(f, (later - 3600, later - 3600))
        assert card()[0] == ["Poster", "poster.png"]
    for copy in (art.parent / "evidence").iterdir():
        copy.unlink()  # another computer: the evidence copies are not in git
    assert card() == first


def test_a_pick_between_written_plans_needs_no_picture_of_the_result(proj, run, new_ticket, facts):
    """ORCH-3588: the owner picked a written plan (.md); its build is in sub-tickets, so no picture is due."""
    assert run("config", "set", "workflow.reviewer", "on", "--by", "human:tester")[0] == 0
    tid = new_ticket("Plan the proof check")
    assert run("ticket", "tidy", tid, "Plan the proof check", "--description", "d", "--done-when",
               "a plan is picked", "--by", "human:tester")[0] == 0  # fmt: skip
    (proj / "a.md").write_text("Plan A\n")
    (proj / "b.md").write_text("Plan B\n")
    args = ["ask", tid, "Which plan?", "--choose", "Which plan?", "--then", "I make the tickets."]
    args += ["--option", "A=Both:a.md", "--option", "B=One:b.md", "--json", "--by", "agent:x"]
    code, out, err = run(*args)
    assert code == 0, out + err
    review.decide(proj, tid, json.loads(out)["id"], "ok", "A", by=ME, via="dashboard", person=True)
    assert (
        run("check", "add", tid, "Make the tickets", "--covers", "a plan is picked", "--by", "agent:x")[0]
        == 0
    )
    assert run("check", "done", tid, "c1", "--pr", PR, "--note", "tickets made", "--by", "agent:x")[0] == 0
    tickets.set_summary(proj, tid, "Plan A picked; build tickets made.", "agent:x")
    tickets.set_status(proj, tid, "review", "human:tester")
    row = _row(proj, tid)
    assert "no picture of the built result" not in row["why"]
