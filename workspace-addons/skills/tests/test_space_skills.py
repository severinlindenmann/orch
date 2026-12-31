"""Issue 7511: a space's skills are on the Skills page under the space's name, with their switch."""

from orch import spacefolder, spaces

from orch_skills import cli, model


def _space(root, name):
    sp, folder = spacefolder.make(root, spaces.create(root, name, "human:t")["id"], "human:t")
    skill = folder / "skills" / "visa-check" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: visa-check\ndescription: Check the visas for a trip.\n---\n", encoding="utf-8")
    return sp


def _rows(root):
    return [s for s in model.skills(root) if s["where"] == "space"]


def test_space_skills_are_listed_with_their_space_and_switch(ws):
    _space(ws, "World trip")
    _space(ws, "Mini game")
    rows = [s for s in model.build(ws)["skills"] if s["where"] == "space"]
    assert sorted(s["from"] for s in rows) == ["Space: Mini game", "Space: World trip"]
    assert len({s["id"] for s in rows}) == 2
    assert all(s["on"] and s["can_off"] and not s["can_delete"] and "copy" not in s for s in rows)

    trip = next(s for s in rows if s["from"] == "Space: World trip")
    assert model.turn(ws, trip["id"], False)["changed"] is True
    assert {s["from"]: s["on"] for s in _rows(ws)} == {"Space: Mini game": True, "Space: World trip": False}
    assert model.turn(ws, trip["id"], True)["changed"] is True
    assert all(s["on"] for s in _rows(ws))


def test_a_finished_space_is_not_listed(ws):
    sp = _space(ws, "World trip")
    spaces.finish(ws, sp["id"], "human:t")
    assert _rows(ws) == []


def test_the_pages_switch_click_reaches_the_space(ws, capsys):
    """The click the dashboard runs (`orch skills act`), with the id the page sends."""
    _space(ws, "World trip")
    target = _rows(ws)[0]["id"]
    for verb, on in (("off", False), ("on", True)):
        assert cli.main(["--dir", str(ws), "act", verb, "--by", "human:Anna", "--json", "--", target]) == 0
        assert _rows(ws)[0]["on"] is on
