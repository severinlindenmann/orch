"""The "You: <name>" person switch: a name only, per workspace, used as the actor of dashboard actions."""

import pytest

from orch_dashboard import actions, data, people


def test_no_person_chosen_keeps_the_computer_user(tmp_path):
    assert people.load(tmp_path) == {"me": None, "people": []}
    assert actions.actor(tmp_path) == actions.actor()


def test_add_person_chooses_them_and_becomes_the_actor(tmp_path):
    out = actions.run_op(tmp_path, "/x/orch", "person.add", {"name": "Anna"}, session=True)
    assert out[0] == 200 and out[2]["people"] == {"me": "Anna", "people": ["Anna"]}
    assert actions.actor(tmp_path) == "human:Anna"
    assert actions.build_argv("log", {"ticket": "t_abc123", "text": "x"}, tmp_path)[-3:-1] == [
        "--by",
        "human:Anna",
    ] or "human:Anna" in actions.build_argv("log", {"ticket": "t_abc123", "text": "x"}, tmp_path)
    actions.run_op(tmp_path, "/x/orch", "person.add", {"name": "Ben"}, session=True)
    actions.run_op(tmp_path, "/x/orch", "person.set", {"name": "Anna"}, session=True)
    assert people.load(tmp_path) == {"me": "Anna", "people": ["Anna", "Ben"]}
    other = tmp_path / "other"
    other.mkdir()
    assert people.current(other) is None  # per workspace


def test_set_only_picks_a_known_person_and_names_are_clean(tmp_path):
    with pytest.raises(actions.BadRequest):
        actions.run_op(tmp_path, "/x/orch", "person.set", {"name": "Nobody"}, session=True)
    with pytest.raises(actions.BadRequest):
        actions.run_op(tmp_path, "/x/orch", "person.add", {"name": "   "}, session=True)
    out = actions.run_op(tmp_path, "/x/orch", "person.add", {"name": "Eve; rm -rf /\n"}, session=True)
    assert out[2]["people"]["me"] == "Eve rm -rf"


def test_watch_only_page_cannot_switch_person(tmp_path):
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(tmp_path, "/x/orch", "person.add", {"name": "Anna"}, session=False)
    assert people.current(tmp_path) is None


def test_state_carries_people_and_who(tmp_path, monkeypatch):
    people.choose(tmp_path, "Anna", add=True)
    assert data._me(tmp_path) == "human:Anna"


def test_agent_written_workspace_file_cannot_change_the_recorded_person(tmp_path):
    import json

    people.choose(tmp_path, "Anna", add=True)
    f = tmp_path / ".orch" / "run" / "dashboard" / "people.json"
    f.write_text(json.dumps({"me": "Mallory", "people": ["Anna", "Mallory"]}))
    assert people.current(tmp_path) == "Anna"
    assert actions.actor(tmp_path) == "human:Anna"


def test_the_login_is_spelled_as_the_terminal_spells_it(tmp_path, monkeypatch):
    """ORCH-5509: one person, one name: the login jürg is human:jürg from the dashboard as from the terminal."""
    import getpass

    from orch import tickets

    monkeypatch.setattr(getpass, "getuser", lambda: "jürg")
    assert actions.computer_user() == "jürg"
    assert actions.actor(tmp_path) == tickets.current_actor_login() == "human:jürg"
    assert actions.computer_user_before() == "j_rg"  # lines already stored under it stay the person's own
    monkeypatch.setattr(getpass, "getuser", lambda: "lume")
    assert actions.computer_user() == "lume" and actions.computer_user_before() == ""
