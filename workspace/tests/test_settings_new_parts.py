"""ORCH-4150 part B: When helpers ask you (.orch/ask-when.md) and Model for each kind of work ([models])."""

from __future__ import annotations

import pytest

from orch import askwhen, config, modelpick, settingrules, tickets
from orch.errors import Refused

H = ("--by", "agent:helper")
P = ("--by", "human:owner")


def test_ask_when_default_list_without_a_file(proj):
    now = askwhen.read(proj)
    assert now == {"lines": list(askwhen.DEFAULT), "own": False, "other": False}
    assert askwhen.save(proj, list(askwhen.DEFAULT)) is False  # the default list: nothing written
    assert not askwhen.path(proj).exists()


def test_ask_when_save_keeps_other_text_and_writes_only_on_change(proj):
    p = askwhen.path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Our rules\n\nRead this first.\n\n- Money\n- Customer data\n\nThanks.\n", encoding="utf-8")
    assert askwhen.read(proj) == {"lines": ["Money", "Customer data"], "own": True, "other": True}
    before = p.stat().st_mtime_ns
    assert askwhen.save(proj, ["Money", "Customer data"]) is False
    assert p.stat().st_mtime_ns == before
    assert askwhen.save(proj, ["Money", " - New words\non screen", "Money", ""]) is True
    text = p.read_text(encoding="utf-8")
    assert text == "# Our rules\n\nRead this first.\n\n- Money\n- New words on screen\n\nThanks.\n"


def test_ask_when_refuses_empty_and_too_long(proj):
    with pytest.raises(Refused):
        askwhen.save(proj, ["", "  "])
    with pytest.raises(Refused):
        askwhen.save(proj, ["x" * 201])
    with pytest.raises(Refused):
        askwhen.save(proj, [f"line {i}" for i in range(31)])


def test_ask_when_reset_keeps_a_copy(proj):
    askwhen.save(proj, ["Money"])
    assert askwhen.reset(proj) is True
    assert not askwhen.path(proj).exists()
    assert "- Money" in (proj / ".orch" / askwhen.BACKUP).read_text(encoding="utf-8")
    assert askwhen.read(proj)["own"] is False
    assert askwhen.reset(proj) is False


def test_only_a_person_changes_when_helpers_ask(proj, run):
    code, _, err = run("config", "ask-when", "set", *H, "--", "Money")
    assert code == 2 and "Only a person" in err
    assert run("config", "ask-when", "reset", *H)[0] == 2
    assert run("config", "ask-when", "show", *H)[0] == 0
    assert run("config", "ask-when", "set", *P, "--", "Money", "Customer data")[0] == 0
    assert askwhen.read(proj)["lines"] == ["Money", "Customer data"]


def test_model_rules_only_a_person_and_auto_clears(proj, run):
    assert config.model_rules(proj) == {}
    code, _, err = run("config", "set", "models.small_bug", "haiku", *H)
    assert code == 2 and "Only a person" in err
    assert run("config", "set", "models.small_bug", "haiku", *P)[0] == 0
    assert config.model_rules(proj) == {"small_bug": "haiku"}
    assert run("config", "set", "models.small_bug", "gpt", *P)[0] == 2
    assert run("config", "set", "models.small_bug", "auto", *P)[0] == 0
    assert config.model_rules(proj) == {}
    rows = {r["key"]: r for r in settingrules.table(proj)}
    assert rows["models.feature"]["who"] == "Only you" and rows["models.feature"]["value"] == "auto"


def test_a_rule_for_the_kind_comes_before_orchs_guess(proj):
    t = {"title": "Fix a typo", "kind": {"name": "small_bug", "by": "agent:x"}}
    assert modelpick.pick(t)[0] == "sonnet"
    name, why = modelpick.pick(t, {"small_bug": "haiku"})
    assert name == "haiku" and "small bug" in why
    assert modelpick.pick({"title": "Fix a typo"}, {"small_bug": "haiku"})[0] == "sonnet"  # no kind: no rule


def test_start_uses_the_rule_but_a_persons_ticket_model_wins(proj):
    tid = tickets.create(proj, "Redesign the page", by="human:owner")["id"]
    tickets.set_kind(proj, tid, "draft", by="human:owner")
    config.set_model_rule(proj, "draft", "fable")
    assert tickets.pick_model(proj, tid, "agent:orch") == "fable"
    tickets.set_model(proj, tid, "opus", by="human:owner")
    assert tickets.pick_model(proj, tid, "agent:orch") == "opus"


def test_ask_when_edits_only_the_first_list(proj):
    """A second list, a sub-bullet and a bullet in a code fence are the person's other text: never touched."""
    p = askwhen.path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = "```\n- in a fence\n```\n- Money\n  - sub point\n- Data\n\n## Notes\n- keep me\n"
    p.write_text(text, encoding="utf-8")
    assert askwhen.read(proj)["lines"] == ["Money"]
    askwhen.save(proj, ["**Customer data**", "-5% price change", "- Money"])
    assert p.read_text(encoding="utf-8") == (
        "```\n- in a fence\n```\n- **Customer data**\n- -5% price change\n- Money\n  - sub point\n- Data\n\n"
        "## Notes\n- keep me\n"
    )


def test_ask_when_reset_copies_any_file_and_keeps_older_copies(proj):
    p = askwhen.path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"- caf\xe9 not utf-8\n")
    assert askwhen.reset(proj) is True
    assert (proj / ".orch" / askwhen.BACKUP).read_bytes() == b"- caf\xe9 not utf-8\n"
    askwhen.save(proj, ["Money"])
    assert askwhen.reset(proj) is True
    assert (proj / ".orch" / askwhen.BACKUP).read_bytes() == b"- caf\xe9 not utf-8\n"
    assert len(list((proj / ".orch").glob("ask-when-*.md.bak"))) == 1


def test_ask_when_never_writes_through_a_link(proj, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("- x\n", encoding="utf-8")
    (proj / ".orch").mkdir(parents=True, exist_ok=True)
    askwhen.path(proj).symlink_to(outside)
    with pytest.raises(Refused):
        askwhen.save(proj, ["Money"])
    with pytest.raises(Refused):
        askwhen.reset(proj)
    assert outside.read_text(encoding="utf-8") == "- x\n"


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ("- Prüfe zuerst\n".encode("cp1252"), "UTF-8"),
        (b"- mine\n" + b"x" * askwhen.MAX_BYTES, "64 KB"),
    ],
)
def test_ask_when_that_cannot_be_read_is_never_shown_as_the_default(proj, run, raw, why):
    """ORCH-5451: helpers read the file themselves, so the default list is not the one in force."""
    p = askwhen.path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(raw)
    now = askwhen.read(proj)
    assert now["own"] is True and now["lines"] == [] and why in now["unreadable"]
    assert now["by_hand"] is False
    code, out, _ = run("config", "ask-when", "show", *H)
    assert code == 0 and "cannot read .orch/ask-when.md" in out and why in out
    assert "default list:" not in out and askwhen.DEFAULT[0] not in out
    for lines in (
        ["Money"],
        list(askwhen.DEFAULT),
    ):  # the default list is a change here too, never "No change"
        with pytest.raises(Refused, match=why):
            askwhen.save(proj, lines)
    assert p.read_bytes() == raw
    assert run("config", "ask-when", "reset", *P)[0] == 0  # the way out: the file is kept as a copy
    assert (proj / ".orch" / askwhen.BACKUP).read_bytes() == raw
    assert "unreadable" not in askwhen.read(proj)


def test_ask_when_that_is_a_link_or_a_folder_is_named(proj, tmp_path):
    p = askwhen.path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.symlink_to(tmp_path / "elsewhere.md")
    assert "link" in askwhen.read(proj)["unreadable"]
    assert askwhen.read(proj)["by_hand"] is True  # reset refuses a link: no button for it
    p.unlink()
    p.mkdir()
    assert "not a file" in askwhen.read(proj)["unreadable"]
    assert askwhen.read(proj)["by_hand"] is True
