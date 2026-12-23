"""ORCH-5224: five bugs in tickets, steps and ticket text, found by reading (third round, after ORCH-5011 and
ORCH-5120). Each test failed before its fix."""

import json

import pytest

from orch import tickets
from orch.errors import Refused

ME = "human:tester"
HELPER = "agent:x"
TOKEN = "ghp_" + "A1b2C3d4E5" * 3  # built here, so the repo holds no token-shaped text
NOT_NUMBERS = ("\u00b2", "\u2460")  # a superscript two, a circled one: str.isdigit says yes, int() says no


def _bytes(proj, tid):
    return tickets.ticket_path(proj, tid).read_bytes()


def _refused_as_secret(proj, run, tid, *argv):
    before = _bytes(proj, tid)
    code, out, err = run(*argv)
    assert code == 2, out + err
    assert "GitHub token" in err and TOKEN not in out + err
    assert _bytes(proj, tid) == before, "nothing is written"


def _step(run, tid, text="one"):
    assert run("check", "add", tid, text, "--by", HELPER)[0] == 0


def _evidence_files(proj, tid):
    folder = proj / ".orch" / "tickets" / tid / "evidence"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


# 1: ticket text is checked for secrets at every door -------------------------------------------------------


@pytest.mark.parametrize("field", ["title", "owner", "note", "done_when", "summary"])
def test_a_patch_checks_its_texts_for_secrets(proj, run, new_ticket, field):
    tid = new_ticket()
    rev = str(tickets.load(proj, tid)["revision"])
    data = json.dumps({field: f"saw {TOKEN}"})
    _refused_as_secret(proj, run, tid, "ticket", "patch", tid, "--if-revision", rev, data, "--by", ME)


def test_a_patch_without_a_secret_still_goes_through(proj, run, new_ticket):
    tid = new_ticket()
    rev = str(tickets.load(proj, tid)["revision"])
    data = json.dumps({"note": "plain words", "status": "ready"})
    code, out, err = run("ticket", "patch", tid, "--if-revision", rev, data, "--by", ME)
    assert code == 0, out + err
    t = tickets.load(proj, tid)
    assert (t["note"], t["status"]) == ("plain words", "ready")


def test_the_helpers_title_and_description_are_checked_for_secrets(proj, run):
    tid = tickets.create(proj, "first words of a long text", ME, title_auto=True)["id"]
    _refused_as_secret(proj, run, tid, "ticket", "title", tid, f"Use {TOKEN}", "--by", HELPER)
    _refused_as_secret(
        proj, run, tid, "ticket", "title", tid, "A title", "--description", f"x {TOKEN}", "--by", HELPER
    )
    assert run("ticket", "title", tid, "A title", "--description", "what and why", "--by", HELPER)[0] == 0
    assert tickets.load(proj, tid)["title"] == "A title"


def test_a_plan_is_checked_for_secrets(proj, run, new_ticket):
    tid = new_ticket()
    _refused_as_secret(
        proj, run, tid, "ticket", "plan", tid, "--goal", f"log in with {TOKEN}", "--by", HELPER
    )
    _refused_as_secret(
        proj, run, tid, "ticket", "plan", tid, "--goal", "g", "--not-included", TOKEN, "--by", HELPER
    )
    assert run("ticket", "plan", tid, "--goal", "a plain goal", "--by", HELPER)[0] == 0


def test_a_renamed_step_is_checked_for_secrets(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    _refused_as_secret(proj, run, tid, "check", "edit", tid, "c1", f"use {TOKEN}", "--by", HELPER)
    assert run("check", "edit", tid, "c1", "one, better", "--by", HELPER)[0] == 0
    assert tickets.load(proj, tid)["checklist"][0]["text"] == "one, better"


def test_what_a_step_covers_and_proves_is_checked_for_secrets(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    _refused_as_secret(proj, run, tid, "check", "add", tid, "two", "--covers", f"x {TOKEN}", "--by", HELPER)
    _refused_as_secret(proj, run, tid, "check", "edit", tid, "c1", "--covers", f"x {TOKEN}", "--by", HELPER)
    _refused_as_secret(
        proj,
        run,
        tid,
        "check",
        "done",
        tid,
        "c1",
        "--note",
        "did it",
        "--proves",
        f"x {TOKEN}",
        "--by",
        HELPER,
    )
    code, out, err = run(
        "check", "done", tid, "c1", "--note", "did it", "--proves", "the page loads", "--by", HELPER
    )
    assert code == 0, out + err
    assert tickets.load(proj, tid)["checklist"][0]["proves"] == ["the page loads"]


def test_the_reason_of_a_wont_do_is_checked_for_secrets(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    _refused_as_secret(proj, run, tid, "check", "wont-do", tid, "c1", "--reason", f"use {TOKEN}", "--by", ME)
    assert run("check", "wont-do", tid, "c1", "--reason", "not needed", "--by", ME)[0] == 0


def test_the_words_of_a_wait_are_checked_for_secrets(proj, run, new_ticket):
    tid = new_ticket()
    _refused_as_secret(proj, run, tid, "wait", tid, "--on", f"external:{TOKEN}", "--by", HELPER)
    rev = str(tickets.load(proj, tid)["revision"])
    wait = {"kind": "time", "until": "2099-01-05T08:00:00Z", "ref": f"the key {TOKEN} is valid"}
    data = json.dumps({"status": "waiting", "waiting_on": wait})
    _refused_as_secret(proj, run, tid, "ticket", "patch", tid, "--if-revision", rev, data, "--by", ME)
    _refused_as_secret(proj, run, tid, "wait", tid, "--on", f"question:{TOKEN}", "--by", HELPER)
    for kind in ("ticket", "question", "external"):
        data = json.dumps({"status": "waiting", "waiting_on": {"kind": kind, "ref": TOKEN}})
        _refused_as_secret(proj, run, tid, "ticket", "patch", tid, "--if-revision", rev, data, "--by", ME)
    assert run("wait", tid, "--on", "external:the delivery", "--by", HELPER)[0] == 0
    assert tickets.load(proj, tid)["waiting_on"] == {"kind": "external", "ref": "the delivery"}


# 2: a tidy that keeps the title is still the one tidy -----------------------------------------------------


def test_a_tidy_that_keeps_the_title_counts_as_tidied(proj):
    tid = tickets.create(proj, "Fix the login page", ME)["id"]
    tickets.tidy(
        proj, tid, "Fix the login page", HELPER, {"done_when": "login works"}, description="what and why"
    )
    t = tickets.load(proj, tid)
    assert tickets.tidied(proj, t)  # a start no longer tells the helper to tidy it again
    assert [h["text"] for h in t["history"]].count(tickets.TIDY_KEPT) == 1
    with pytest.raises(Refused, match="already tidied"):
        tickets.tidy(proj, tid, "Another title", HELPER)
    assert tickets.load(proj, tid)["title"] == "Fix the login page"


def test_a_tidy_after_a_persons_rename_counts_as_tidied(proj, run):
    tid = tickets.create(proj, "login", ME)["id"]
    assert run("ticket", "edit", tid, "--title", "Fix the login page", "--by", ME)[0] == 0
    tickets.tidy(proj, tid, "Login page fix", HELPER, kind_name="bug")
    t = tickets.load(proj, tid)
    assert t["title"] == "Fix the login page" and tickets.tidied(proj, t)
    with pytest.raises(Refused, match="already tidied"):
        tickets.tidy(proj, tid, "Login page fix", HELPER, description="later words")


# 3: no check run on a step a person set aside -------------------------------------------------------------


def test_a_check_run_is_not_recorded_on_a_wont_do_step(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    assert run("check", "wont-do", tid, "c1", "--by", ME)[0] == 0
    before = _bytes(proj, tid)
    code, out, err = run("check", "record", tid, "c1", "--cmd", "pytest", "--exit", "1", "--by", HELPER)
    assert code == 2 and "won't do" in err, out + err
    assert _bytes(proj, tid) == before
    t = tickets.load(proj, tid)
    assert t["checklist"][0]["evidence"] == []
    assert tickets.proof_state(t, proj)["level"] != "fail"  # it read "1 task failed" beside "All resolved"


def test_a_check_run_is_still_recorded_on_an_open_step(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    assert run("check", "record", tid, "c1", "--cmd", "pytest", "--exit", "1", "--by", HELPER)[0] == 0
    assert tickets.proof_state(tickets.load(proj, tid), proj)["per_item"] == {"c1": "failed"}


# 4: a refused `check done --file` copies nothing ----------------------------------------------------------


def test_no_file_is_copied_for_a_wont_do_step(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    assert run("check", "wont-do", tid, "c1", "--by", ME)[0] == 0
    (proj / "result.txt").write_text("what came out", encoding="utf-8")
    code, out, err = run("check", "done", tid, "c1", "--file", "result.txt", "--by", HELPER)
    assert code == 2 and "won't do" in err, out + err
    assert _evidence_files(proj, tid) == []


def test_no_file_is_copied_when_other_evidence_of_the_call_is_refused(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    (proj / "result.txt").write_text("what came out", encoding="utf-8")
    code, out, err = run(
        "check", "done", tid, "c1", "--file", "result.txt", "--evidence", "not json", "--by", HELPER
    )
    assert code == 2 and "Evidence must be JSON" in err, out + err
    assert _evidence_files(proj, tid) == []
    assert tickets.load(proj, tid)["checklist"][0]["done"] is False
    code, out, err = run("check", "done", tid, "c1", "--file", "result.txt", "--by", HELPER)
    assert code == 0, out + err
    assert _evidence_files(proj, tid) == ["result.txt"]


# 5: a superscript or circled digit is no number -----------------------------------------------------------


@pytest.mark.parametrize("odd", NOT_NUMBERS)
def test_a_step_named_by_a_digit_that_is_no_number_is_refused_in_plain_words(proj, run, new_ticket, odd):
    tid = new_ticket()
    _step(run, tid)
    code, out, err = run("check", "done", tid, odd, "--note", "x", "--by", HELPER)
    assert code == 2 and "has no check" in err, out + err
    assert run("check", "done", tid, "1", "--note", "x", "--by", HELPER)[0] == 0  # a plain number works


@pytest.mark.parametrize("odd", NOT_NUMBERS)
def test_a_reference_named_by_a_digit_that_is_no_number_is_refused_in_plain_words(proj, run, new_ticket, odd):
    tid = new_ticket()
    assert run("ref", "add", tid, "https://example.com/x", "--by", HELPER)[0] == 0
    for argv in (("ref", "rm", tid, odd), ("ref", "set", tid, odd, "--status", "open")):
        code, out, err = run(*argv, "--by", HELPER)
        assert code == 2 and "has no reference" in err, out + err
    assert len(tickets.load(proj, tid)["refs"]) == 1
    assert run("ref", "rm", tid, "1", "--by", HELPER)[0] == 0  # a plain number works
    assert tickets.load(proj, tid)["refs"] == []


@pytest.mark.parametrize("odd", NOT_NUMBERS)
def test_a_search_for_a_digit_that_is_no_number_finds_nothing(proj, run, new_ticket, odd):
    new_ticket("Do the thing")
    code, out, err = run("ticket", "list", "--search", odd)
    assert code == 0 and "No tickets match" in out, out + err
    code, out, err = run("ticket", "list", "--search", "1")
    assert code == 0 and "Do the thing" in out, out + err  # its number still finds it


def test_no_file_is_copied_when_what_it_proves_holds_a_secret(proj, run, new_ticket):
    tid = new_ticket()
    _step(run, tid)
    (proj / "result.txt").write_text("what came out", encoding="utf-8")
    argv = ("check", "done", tid, "c1", "--file", "result.txt", "--proves", f"saw {TOKEN}", "--by", HELPER)
    _refused_as_secret(proj, run, tid, *argv)
    assert _evidence_files(proj, tid) == []
