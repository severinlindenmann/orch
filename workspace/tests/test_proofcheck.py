"""ORCH-4329 stage 1: the proof check at the move to Review (a program), its points on the ticket and the
card, and the one send-back counter it shares with the reviewers."""

from __future__ import annotations

import pytest
from test_pictures import _art, menu

from orch import proofcheck, review, reviewer, tickets

AGENT = "agent:claude"
PR = "https://github.com/acme/app/pull/4474"


def _ticket(proj, run, new_ticket, title="Fix the counter", done_when=None):
    tid = new_ticket(title)
    assert run("check", "add", tid, "Do the work", "--by", "human:tester")[0] == 0
    if done_when:
        assert run("ticket", "tidy", tid, title, "--description", "d", "--done-when", done_when,
                   "--by", "human:tester")[0] == 0  # fmt: skip
    tickets.set_summary(proj, tid, "Done.", "human:tester")
    return tid


def _done(run, tid, *ev):
    code, _out, err = run("check", "done", tid, "c1", *ev, "--by", "human:tester")
    assert code == 0, err


def _finish(proj, tid):
    return tickets.set_status(proj, tid, "done", AGENT)


def test_code_with_a_pull_request_and_no_test_run_is_sent_back_with_the_list(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    _done(run, tid, "--pr", PR)
    with pytest.raises(tickets.Refused) as e:
        _finish(proj, tid)
    msg = str(e.value)
    assert "evidence check (code work)" in msg and "send-back 1 of 2" in msg
    assert "a check or test that ran: missing" in msg
    assert reviewer.rounds(proj, tid) == 1
    assert tickets.load(proj, tid)["status"] != "review"

    _done(run, tid, "--command", "uv run pytest -q")
    t = _finish(proj, tid)
    assert t["status"] == "review"
    pc = t["proof_check"]
    assert (pc["kind"], pc["shown"], pc["total"]) == ("code", 2, 2)
    assert any(h["text"].startswith("Evidence check (code work): 2 of 2 shown") for h in t["history"])


def test_a_failed_run_is_not_a_check_that_ran_fine(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    rec = ("check", "record", tid, "c1", "--cmd", "uv run pytest -q", "--by", AGENT)
    assert run(*rec, "--exit", "1")[0] == 0
    _done(run, tid, "--pr", PR)
    with pytest.raises(tickets.Refused, match="a check or test that ran: missing"):
        _finish(proj, tid)
    assert run(*rec, "--exit", "0")[0] == 0  # fixed and run again
    t = _finish(proj, tid)
    assert t["status"] == "review" and t["proof_check"]["shown"] == 2


def test_out_of_rounds_it_goes_to_review_marked_never_blocked(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    _done(run, tid, "--pr", PR)
    for n in (1, 2):
        with pytest.raises(tickets.Refused) as e:
            _finish(proj, tid)
        assert f"send-back {n} of 2" in str(e.value)
    t = _finish(proj, tid)  # third try: the person's now
    assert t["status"] == "review"
    assert t["proof_check"]["rounds"] == 2
    assert any("Sent back twice already: it is yours now" in h["text"] for h in t["history"])
    card = review.check_card(t, proj)
    assert {"text": "Evidence check: 1 missing", "tone": "bad"} in card["preview"]["chips"]
    assert not any("Evidence check" in d for d in card["preview"].get("details") or [])  # once, in the strip
    assert card["left"]["title"] == "Evidence check: 1 missing" and card["left"]["tone"] == "bad"
    assert card["left"]["text"] == (
        "A check or test that ran: missing (code work). Sent back twice already, so it is yours now."
    )
    assert card["suggest"] == "no" and "tested" not in card.get("why", "") and card["left"]["icon"] == "list"


def test_the_reviewers_see_the_same_counter(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    reviewer.add_round(proj, tid)
    assert reviewer.rounds(proj, tid) == 1
    assert reviewer._back_or_leave("x", 1)["verdict"] == "back"  # one round left
    reviewer.add_round(proj, tid)
    assert reviewer._back_or_leave("x", reviewer.rounds(proj, tid)) == {
        "verdict": "leave",
        "why": "sent back twice already and still: x.",
    }
    # a pass that read the state before a round was counted never writes it away
    st = reviewer._read_state(proj)
    st[tid]["back"] = 0
    reviewer._write_state(proj, st)
    assert reviewer.rounds(proj, tid) == 2


def test_a_done_when_part_with_no_task_is_a_missing_point(proj, run, new_ticket):
    tid = _ticket(
        proj, run, new_ticket, "Tidy the notes", done_when="Notes are tidy; the old ones are archived"
    )
    _done(run, tid, "--note", "tidied")
    res = proofcheck.check(proj, tickets.load(proj, tid))
    point = next(p for p in res["points"] if p["name"] == "every part of Done when has evidence")
    assert point["state"] == "missing" and "archived" in point["what"]
    with pytest.raises(tickets.Refused):
        _finish(proj, tid)


def test_other_work_with_evidence_passes_and_gets_its_points(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Water the plants")
    _done(run, tid, "--note", "watered")
    t = _finish(proj, tid)
    assert t["status"] == "review"
    assert t["proof_check"]["kind"] == "other"
    assert proofcheck.chip(t["proof_check"]) is None  # nothing a program could check: no chip


def test_kinds_of_work_and_their_must_proofs(proj, run, new_ticket):
    cases = [
        ("Slides for the Friday meeting", ("--note", "made"), "document", ["file", "preview"]),
        ("Newsletter for December", ("--url", "https://example.com/draft"), "campaign", ["preview"]),
        ("Research hosting prices", ("--note", "x" * 250), "research", []),
        ("Move the backup server", ("--command", "systemctl status backup"), "ops", []),
    ]
    for title, ev, kind, missing in cases:
        tid = _ticket(proj, run, new_ticket, title)
        _done(run, tid, *ev)
        res = proofcheck.check(proj, tickets.load(proj, tid))
        assert res["kind"] == kind, title
        names = {v: k for k, v in proofcheck.PROOFS.items()}
        assert res["missing"] == [], title  # guessed from words: shown, never sent back
        assert [names[n] for n in res["unsure"]] == missing, title
        assert _finish(proj, tid)["status"] == "review", title


def test_visual_work_needs_its_pictures_and_shows_them_as_a_point(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Left menu: hint when More is cut off")
    after = _art(proj, tid, "menu-after-1280x600.png", menu(300, 600, hint=True))
    _done(run, tid, "--file", after, "--title", "After: hint", "--pr", PR, "--command", "node --test x")
    t = _finish(proj, tid)
    pc = t["proof_check"]
    assert pc["kind"] == "screen" and (pc["shown"], pc["total"]) == (3, 3)
    card = review.check_card(t, proj)
    assert card["preview"]["chips"][-1] == {"text": "Evidence check: 3 of 3 shown", "tone": "ok"}
    assert card["left"]["tone"] == "ok" and card["left"]["text"].endswith("Evidence check: 3 of 3 shown.")


def test_no_picture_is_marked_and_burns_no_round(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Left menu: hint when More is cut off")
    before = _art(proj, tid, "menu-before-1280x600.png", menu(300, 600))
    _done(run, tid, "--file", before, "--title", "Before: no hint", "--pr", PR, "--command", "node --test x")
    t = tickets.set_status(proj, tid, "done", AGENT, no_picture="ci-only")
    assert t["status"] == "review"
    assert reviewer.rounds(proj, tid) == 0
    point = next(p for p in t["proof_check"]["points"] if p["name"] == "pictures of the result")
    assert point["state"] == "marked"
    assert proofcheck.chip(t["proof_check"])["tone"] == "warn"


def test_a_person_moving_it_is_never_checked(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    _done(run, tid, "--pr", PR)
    t = tickets.set_status(proj, tid, "review", "human:tester")
    assert t["status"] == "review" and "proof_check" not in t


def test_work_orchs_own_programs_make_or_finish_is_not_checked(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket, "Security review: pull request #12")
    _done(run, tid, "--pr", PR)
    t = tickets.set_status(proj, tid, "done", "agent:release-keeper")
    assert t["status"] in ("review", "done") and "proof_check" not in t


def test_a_guessed_kind_shows_a_yellow_chip_and_a_pull_request_named_in_a_link_is_no_code(
    proj, run, new_ticket
):
    tid = _ticket(proj, run, new_ticket, "Slides for the Friday meeting")
    _done(run, tid, "--note", "made", "--url", PR)  # a source, not the work's own pull request
    t = _finish(proj, tid)
    assert t["proof_check"]["kind"] == "document"
    assert proofcheck.chip(t["proof_check"]) == {
        "text": "Evidence check: 1 missing",
        "tone": "warn",
    }  # the link counts as the result, no preview


def test_a_ticket_the_relay_made_is_ordinary_work_and_checked(proj, run, new_ticket):
    tid = _ticket(proj, run, new_ticket)
    t = tickets.load(proj, tid)
    t["history"][0]["by"] = "agent:relay"
    tickets.save(proj, t)
    _done(run, tid, "--pr", PR)
    with pytest.raises(tickets.Refused):
        _finish(proj, tid)


DW_4412 = (
    "One pull request with core (space on cards and counts) and dashboard (Space Review tab, "
    "In Spaces block, menu numbers, Work tab, Tickets list, Home row, Finish question), mockup, kit and "
    "click-through is in the merge queue."
)


def test_orch_4412_a_pr_step_not_linked_to_the_done_when_part_is_sent_back_then_the_card_agrees(
    proj, run, new_ticket
):
    """ORCH-4425: ORCH-4412 reached Review with its one Done-when part on no task (the PR step had no
    --proves), and the card said 'A part you asked for may be missing'. The move is sent back; once the
    step proves the part, the card shows it with evidence."""
    tid = new_ticket("Space Review 1")
    assert run("check", "add", tid, "Test it, open the pull request and put it in the merge queue",
               "--by", "human:tester")[0] == 0  # fmt: skip
    assert run("ticket", "tidy", tid, "Space Review 1", "--description", "d", "--done-when", DW_4412,
               "--by", "human:tester")[0] == 0  # fmt: skip
    tickets.set_summary(proj, tid, "Done.", "human:tester")
    _done(run, tid, "--pr", PR, "--command", "uv run pytest -q")
    with pytest.raises(tickets.Refused) as e:
        _finish(proj, tid)
    assert "every part of Done when has evidence: missing" in str(e.value)
    code, _out, err = run("check", "done", tid, "c1", "--pr", PR, "--proves", DW_4412, "--by", "human:tester")
    assert code == 0, err
    t = _finish(proj, tid)
    assert t["status"] == "review"
    card = review.check_card(t, proj)
    assert [p["state"] for p in card["parts"]] == ["ok"]
    assert card.get("need") != "A part you asked for may be missing"


def test_a_wont_do_step_does_not_cover_a_done_when_part_at_the_move_to_review(proj, run, new_ticket):
    """ORCH-4425: the check at the move to Review and the Review card use one rule: a part whose only
    task is Won't do has no evidence on the card, so the move to Review is sent back for it too."""
    tid = _ticket(
        proj, run, new_ticket, "Tidy the notes", done_when="Notes are tidy; the old ones are archived"
    )
    assert run("check", "add", tid, "Archive", "--covers", "the old ones are archived",
               "--by", "human:tester")[0] == 0  # fmt: skip
    tickets.apply_op(proj, tid, lambda t: tickets._mark_wont_do(t, "c2", "human:tester"), by="human:tester")
    code, _out, err = run("check", "done", tid, "c1", "--note", "tidied", "--proves", "Notes are tidy",
                          "--by", "human:tester")  # fmt: skip
    assert code == 0, err
    parts = review.check_parts(tickets.load(proj, tid))
    assert [p["state"] for p in parts] == ["ok", "missing"]
    with pytest.raises(tickets.Refused) as e:
        _finish(proj, tid)
    assert "archived" in str(e.value)


def _two_parts(proj, run, new_ticket):
    """Done when with two parts: c1 proves the first, c2 covers the second (both still open)."""
    tid = _ticket(
        proj, run, new_ticket, "Tidy the notes", done_when="Notes are tidy; the old ones are archived"
    )
    assert run("check", "add", tid, "Archive", "--covers", "the old ones are archived",
               "--by", "human:tester")[0] == 0  # fmt: skip
    code, _out, err = run("check", "done", tid, "c1", "--note", "tidied", "--proves", "Notes are tidy",
                          "--by", "human:tester")  # fmt: skip
    assert code == 0, err
    return tid


def _archive_still_open(proj, run, tid):
    pass  # c2 stays open: the card shows its part as missing


def _archive_run_failed(proj, run, tid):
    code, _out, err = run("check", "done", tid, "c2", "--command", "archive.sh", "--by", "human:tester")
    assert code == 0, err
    code, _out, err = run("check", "record", tid, "c2", "--cmd", "archive.sh", "--exit", "1",
                          "--by", "human:tester")  # fmt: skip
    assert code == 0, err


def _archive_done(proj, run, tid):
    code, _out, err = run("check", "done", tid, "c2", "--note", "archived", "--by", "human:tester")
    assert code == 0, err


@pytest.mark.parametrize(
    "step, card_state",
    [(_archive_still_open, "missing"), (_archive_run_failed, "fail"), (_archive_done, "ok")],
)
def test_the_move_to_review_is_refused_exactly_when_the_card_shows_a_part_without_evidence(
    proj, run, new_ticket, step, card_state
):
    """ORCH-4425 (owner): a helper's move to Review is refused while a Done-when part the Review card would
    show as missing has no evidence. The part has a task in every case: an open task is refused as before
    ("not checked yet"); a task whose newest run failed passed the old "has a task" check and is now refused
    by the card's own rule."""
    tid = _two_parts(proj, run, new_ticket)
    step(proj, run, tid)
    assert [p["state"] for p in review.check_parts(tickets.load(proj, tid))] == ["ok", card_state]
    if card_state == "ok":
        assert _finish(proj, tid)["status"] == "review"
        return
    with pytest.raises(tickets.Refused) as e:
        _finish(proj, tid)
    if card_state == "fail":
        assert "every part of Done when has evidence: missing" in str(e.value) and "archived" in str(e.value)
    assert tickets.load(proj, tid)["status"] != "review"


def test_a_part_past_the_cards_twelve_is_checked_too(proj, run, new_ticket):
    """The card lists the first 12 parts; the check at the move to Review reads every part."""
    dw = "; ".join(f"Part number {n} is finished" for n in range(1, 14))
    tid = _ticket(proj, run, new_ticket, "Thirteen parts", done_when=dw)
    proves = [a for n in range(1, 13) for a in ("--proves", f"Part number {n} is finished")]
    code, _out, err = run("check", "done", tid, "c1", "--note", "done", *proves, "--by", "human:tester")
    assert code == 0, err
    assert all(p["state"] == "ok" for p in review.check_parts(tickets.load(proj, tid)))
    with pytest.raises(tickets.Refused) as e:
        _finish(proj, tid)
    assert "Part number 13" in str(e.value)


def test_a_written_note_needs_no_rendered_view_and_the_word_report_makes_no_data_work(proj, run, new_ticket):
    """31 Dec count over 1,230 tickets: every yellow hint on documents (33 of 33) was a plain .md note, and
    the data hints (18) came from words like "report" on tickets with no data file."""
    tid = _ticket(proj, run, new_ticket, "Find why the morning mail stopped")
    folder = tickets.artifacts_dir(proj, tid)
    (folder / "diagnosis.md").write_text("# Cause\nThe disk was full.\n")
    _done(run, tid, "--file", str(folder / "diagnosis.md"))
    res = proofcheck.check(proj, tickets.load(proj, tid))
    assert res["kind"] == "research" and res["unsure"] == [] and res["shown"] == res["total"] == 1

    tid = _ticket(proj, run, new_ticket, "Answer the disk report from the office")
    _done(run, tid, "--note", "answered")
    assert proofcheck.check(proj, tickets.load(proj, tid))["kind"] == "other"

    # still asked for: a real export with no file, and a designed document with only a note beside it
    tid = _ticket(proj, run, new_ticket, "Export the customers as csv")
    _done(run, tid, "--note", "exported")
    res = proofcheck.check(proj, tickets.load(proj, tid))
    assert res["kind"] == "data" and proofcheck.PROOFS["file"] in res["unsure"]
    for title, kind in (
        ("Import the old contacts", "data"),
        ("Set up the DNS records", "ops"),
        ("Make the start page faster", "speed"),
    ):  # a note beside the work does not stand in for the check that ran
        tid = _ticket(proj, run, new_ticket, title)
        folder = tickets.artifacts_dir(proj, tid)
        (folder / "notes.md").write_text("# Notes\n")
        _done(run, tid, "--file", str(folder / "notes.md"))
        res = proofcheck.check(proj, tickets.load(proj, tid))
        assert res["kind"] == kind and proofcheck.PROOFS["check"] in res["unsure"]
    tid = _ticket(proj, run, new_ticket, "Slides for the Friday meeting")
    folder = tickets.artifacts_dir(proj, tid)
    (folder / "outline.md").write_text("# Outline\n")
    _done(run, tid, "--file", str(folder / "outline.md"))
    res = proofcheck.check(proj, tickets.load(proj, tid))
    assert res["kind"] == "document" and proofcheck.PROOFS["preview"] in res["unsure"]
