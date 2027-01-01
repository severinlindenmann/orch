"""ORCH-4329 part 3: what finished work must show, a workspace's own list (.orch/proof.md)."""

from __future__ import annotations

import json

import pytest
from test_proofcheck import PR, _done, _finish, _ticket

from orch import proofcheck, prooflist, tickets


def _set(run, *lines, by="human:tester"):
    return run("config", "proof-list", "set", "--by", by, "--json", "--", *lines)


def test_without_a_file_the_list_is_orchs_own(proj):
    d = prooflist.read(proj)
    assert d["own"] is False and d["kinds"] == proofcheck.KINDS and len(d["lines"]) == len(proofcheck.KINDS)
    assert "code: pull request, tests" in d["lines"] and "other: nothing" in d["lines"]
    assert "campaign: file, preview, sources (welcome)" in d["lines"]
    assert d["said"] == f"orch understood all {len(d['lines'])} lines."
    assert prooflist.save(proj, d["lines"]) is False and not prooflist.path(proj).exists()


def test_the_saved_list_decides_what_is_sent_back(proj, run, new_ticket):
    code, out, err = _set(run, "code: pull request, sources")
    assert code == 0, err
    assert json.loads(out)["changed"] is True
    tid = _ticket(proj, run, new_ticket)
    _done(run, tid, "--pr", PR, "--command", "pytest")
    with pytest.raises(tickets.Refused, match=r"a source \(a link\): missing"):
        _finish(proj, tid)
    assert _set(run, "code: pull request")[0] == 0
    tid2 = _ticket(proj, run, new_ticket, "Fix the other counter")
    _done(run, tid2, "--pr", PR)  # no test run: this workspace does not ask for one
    assert _finish(proj, tid2)["status"] == "review"


def test_done_when_and_visual_work_are_checked_whatever_the_list_says(proj, run, new_ticket):
    assert _set(run, "code: nothing")[0] == 0
    tid = _ticket(proj, run, new_ticket, done_when="The counter counts; it resets at midnight")
    _done(run, tid, "--pr", PR)
    with pytest.raises(tickets.Refused, match="every part of Done when"):
        _finish(proj, tid)


def test_a_word_orch_does_not_know_is_kept_and_named(proj, run):
    code, out, _err = _set(run, "code: pull request, tets", "Fotos: pictures", "data: blah")
    d = json.loads(out)
    assert code == 0 and "code: pull request, tets" in d["lines"] and "Fotos: pictures" in d["lines"]
    assert "“tets” at code" in d["said"] and "“Fotos” is not a kind of work" in d["said"]
    k = prooflist.kinds(proj)
    assert k["code"] == proofcheck.KINDS["code"]  # a slip never switches a check off
    assert (
        k["data"] == proofcheck.KINDS["data"]
    )  # only unknown words: the check is not switched off by a slip


def test_other_text_in_the_file_stays_and_a_kind_left_out_goes_back_to_the_default(proj):
    p = prooflist.path(proj)
    p.parent.mkdir(exist_ok=True)
    p.write_text(
        "# Our rules\n\nAsk Anna first.\n\n## code\n\n- tests\n\n"
        "Long runs on the big Mac.\n\n## data\n- file\n"
    )
    assert prooflist.kinds(proj)["code"][1] == ("tests",)
    assert prooflist.save(proj, ["code: pull request", "screen: pictures"]) is True
    text = p.read_text()
    assert "Ask Anna first." in text and "Long runs on the big Mac." in text and "## data" not in text
    k = prooflist.kinds(proj)
    assert (k["code"][1], k["screen"][1]) == (("pull request",), ("pictures",))
    assert k["data"] == proofcheck.KINDS["data"]
    assert prooflist.save(proj, prooflist.read(proj)["lines"]) is False  # what the page shows saves as it is


def test_a_bad_line_saves_nothing(proj, run):
    for bad in (["tests and pictures"], ["code: tests", "Code: pictures"], ["code: " + "x" * 200], [" "]):
        with pytest.raises(tickets.Refused):
            prooflist.save(proj, bad)
    assert not prooflist.path(proj).exists()


def test_only_a_person_changes_it_and_reset_keeps_a_copy(proj, run):
    code, out, err = _set(run, "code: nothing", by="agent:claude")
    assert code == 2 and "Only a person" in out + err
    assert run("config", "proof-list")[0] == 0
    assert _set(run, "code: tests")[0] == 0
    assert run("config", "proof-list", "reset", "--by", "agent:claude")[0] == 2
    assert run("config", "proof-list", "reset", "--by", "human:tester")[0] == 0
    assert not prooflist.path(proj).exists() and (proj / ".orch" / "proof.md.bak").exists()
    code, out, _ = run("config", "changes", "--json")
    assert "What finished work must show" in out


def test_a_file_orch_cannot_read_is_named_and_the_defaults_count(proj):
    prooflist.path(proj).parent.mkdir(exist_ok=True)
    prooflist.path(proj).write_bytes("## code\n- pr\u00fcfen\n".encode("cp1252"))
    d = prooflist.read(proj)
    assert d["own"] and "UTF-8" in d["unreadable"] and "default list counts" in d["said"]
    assert prooflist.kinds(proj) == proofcheck.KINDS
    with pytest.raises(tickets.Refused, match="Nothing was saved"):
        prooflist.save(proj, ["code: tests"])


def test_a_video_is_a_word_too(proj, run, new_ticket):
    assert _set(run, "code: pull request, video")[0] == 0
    tid = _ticket(proj, run, new_ticket)
    _done(run, tid, "--pr", PR)
    with pytest.raises(tickets.Refused, match="a video of the result: missing"):
        _finish(proj, tid)
