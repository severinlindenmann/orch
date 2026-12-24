"""ORCH-5509: the one name rule (personid, ORCH-3473) in the places that still had the A-Z only rule: the resume
line, an own quote on a card, the review page's actor and a phone's name."""

import json

import pytest

from orch import brake, cardcontext, personid, relay, review_server, whoami


@pytest.mark.parametrize("by", ["human:Jürg Müller", "human:jürg", "human:O'Brien"])
def test_the_resume_line_names_a_person_with_an_umlaut_or_apostrophe(proj, run, by):
    brake.pause(proj, by)
    brake.resume(proj, by)
    assert brake.resumed(proj)["by"] == by and brake.resumed(proj)["paused_by"] == by
    out = run("status")[1]
    assert f"turned back on by {by} on" in out and f"({by} had stopped it)" in out


def test_the_resume_line_shows_the_name_of_a_sign_in_id(proj, run):
    personid.remember(proj, "pw.p_1a2b3c4d5e6f", "Jürg Müller")
    brake.pause(proj, "human:t")
    brake.resume(proj, "human:pw.p_1a2b3c4d5e6f")
    out = run("status")[1]
    assert "turned back on by Jürg Müller on" in out and "pw.p_1a2b3c4d5e6f" not in out


def test_a_resume_trace_edited_by_hand_still_prints_only_a_plain_actor(proj):
    brake.pause(proj, "human:t")
    brake.resume(proj, "human:Jürg Müller")
    p = proj / ".orch" / "run" / "resumed.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    for bad in ("human:x\x1b[2J", "human:<b>", "human: lea", "human:" + "ü" * 65):
        p.write_text(json.dumps({**d, "by": bad}), encoding="utf-8")
        assert brake.resumed(proj)["by"] == "unknown", bad


@pytest.mark.parametrize("name", ["Jürg Müller", "O'Brien"])
def test_the_own_name_on_a_card_is_written_as_chosen(proj, monkeypatch, name):
    monkeypatch.setattr(whoami, "current", lambda root: name)
    assert cardcontext._me(proj) == "human:" + name  # what the person's lines carry: the quote reads "you"


def test_with_no_name_chosen_the_card_and_the_review_page_spell_the_login_as_the_terminal_does(proj, monkeypatch):
    import getpass

    from orch import tickets

    monkeypatch.setattr(whoami, "current", lambda root: None)
    monkeypatch.setattr(getpass, "getuser", lambda: "jürg")
    assert tickets.current_actor_login() == "human:jürg"
    assert cardcontext._me(proj) == "human:jürg"
    assert review_server._actor() == "human:jürg"
    assert personid.valid_actor(review_server._actor())


@pytest.mark.parametrize(
    ("name", "by"),
    [
        ("Jürg's iPhone", "human:Jürg's iPhone"),
        ("Anna iPhone", "human:Anna iPhone"),
        ("<b>\x1b[2J", "human:b2J"),  # other characters are dropped, never kept
        ("pr_k3f9q2m1xa", "human:ph_abc"),  # the shape of an id: the phone's own id instead
        ("", "human:ph_abc"),
    ],
)
def test_a_phone_name_keeps_its_letters(name, by):
    assert relay._phone_by({"name": name}, "ph_abc") == by
    assert personid.valid_actor(by)
