"""ORCH-4888: a folder where `orch init` never ran gets no ticket and no half workspace."""

import json

import pytest

from orch import cli

pytestmark = pytest.mark.real_setup_check


def test_ticket_new_without_setup_is_refused_and_writes_nothing(proj, run):
    code, out, err = run("ticket", "new", "Hello")
    assert code == 2 and "Created" not in out
    assert "run: orch init" in err and len(err.strip().splitlines()) == 1
    assert list(proj.iterdir()) == []


def test_ticket_new_without_setup_says_so_in_json(proj, run):
    code, out, _ = run("ticket", "new", "Hello", "--json")
    assert code == 2 and "run: orch init" in json.loads(out)["error"]
    assert not (proj / ".orch").exists()


@pytest.mark.parametrize("args", [(), ("--all",), ("--search", "bread"), ("--waiting",)])
def test_ticket_list_without_setup_names_init(proj, run, args):
    code, out, _ = run("ticket", "list", *args)
    assert code == 0
    assert "No orch workspace here yet." in out and out.rstrip().endswith("orch init")
    assert "ticket new" not in out
    assert not (proj / ".orch").exists()


def test_ticket_list_json_without_setup_keeps_its_shape(proj, run):
    code, out, _ = run("ticket", "list", "--json")
    assert code == 0 and json.loads(out) == []


def test_a_parent_with_only_agents_never_gets_a_ticket(proj, run, monkeypatch):
    (proj / ".agents" / "skills").mkdir(parents=True)
    here = proj / "Other Project"
    here.mkdir()
    monkeypatch.chdir(here)
    assert cli._find_root() == here.resolve()
    assert run("ticket", "new", "Stray")[0] == 2
    assert not (proj / ".orch").exists() and not (here / ".orch").exists()

    assert run("init", "--yes")[0] == 0
    assert run("ticket", "new", "Mine")[0] == 0
    assert not (proj / ".orch").exists()
    assert "Mine" in run("ticket", "list")[1]


def test_a_folder_with_agents_inside_a_workspace_uses_that_workspace(proj, run, monkeypatch):
    assert run("init", "--yes")[0] == 0
    sub = proj / "repo"
    (sub / ".agents").mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert run("ticket", "new", "From the inner folder")[0] == 0
    assert not (sub / ".orch").exists()
    monkeypatch.chdir(proj)
    assert "From the inner folder" in run("ticket", "list")[1]


@pytest.mark.parametrize(
    "args",
    [
        ("agent", "add", "fake", "--command", "python3 agent.py {prompt}"),
        ("agent", "claude"),
        ("set", "workspace.name", "Shop"),
        ("set", "workflow.agents_may_finish", "off"),
        ("ask-when", "set", "--", "it costs money"),
        ("ask-when", "reset"),
    ],
)
def test_a_writing_config_line_without_setup_is_refused_and_writes_nothing(proj, run, args):
    """ORCH-5341: `orch config agent add` made .orch/config.toml and nothing else, half a workspace."""
    code, out, err = run("config", *args)
    assert code == 2 and out == ""
    assert "run: orch init" in err and len(err.strip().splitlines()) == 1
    assert list(proj.iterdir()) == []


def test_a_writing_config_line_without_setup_says_so_in_json(proj, run):
    code, out, _ = run("config", "agent", "add", "fake", "--command", "x {prompt}", "--json")
    assert code == 2 and "run: orch init" in json.loads(out)["error"]
    assert not (proj / ".orch").exists()


@pytest.mark.parametrize("args", [("get",), ("get", "workspace.agent"), ("ask-when",), ("changes",)])
def test_a_reading_config_line_without_setup_still_answers_and_writes_nothing(proj, run, args):
    assert run("config", *args)[0] == 0
    assert not (proj / ".orch").exists()


def test_config_agent_add_works_after_init(proj, run):
    assert run("init", "--yes")[0] == 0
    code, out, _ = run("config", "agent", "add", "fake", "--command", "python3 agent.py {prompt}")
    assert code == 0 and "Added fake" in out


def test_space_new_without_setup_is_refused_and_writes_nothing(proj, run):
    """ORCH-4984: it made .orch/ with a space and no skill, half a workspace."""
    code, out, err = run("space", "new", "Trip")
    assert code == 2 and out == ""
    assert "run: orch init" in err and len(err.strip().splitlines()) == 1
    assert list(proj.iterdir()) == []


def test_space_new_works_after_init(proj, run):
    assert run("init", "--yes")[0] == 0
    code, out, _ = run("space", "new", "Trip")
    assert code == 0 and "Made the space" in out
